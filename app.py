"""
ClipSAI Pro - AI Viral Video Clipper (Optimized Edition)
Content-Aware Processing untuk Dakwah, Podcast, dan Lainnya

Perubahan utama dari versi sebelumnya:
- Per-job isolation (UUID) -> aman untuk multi-user, tidak ada file yang tabrakan
- Parallel chunk analysis ke Ollama (ThreadPoolExecutor) -> analisis AI jauh lebih cepat
- Parallel ffmpeg cutting + hardware encoder detection (NVENC jika ada) -> cutting lebih cepat
- Retry + exponential backoff untuk panggilan Ollama -> tahan network/GPU hiccup
- VAD filter di Whisper -> skip bagian silence, transkripsi lebih cepat
- Transcript caching (hash source) -> re-run dengan setting beda tidak perlu transkripsi ulang
- Per-clip error handling di rendering -> 1 clip gagal tidak menggagalkan semua clip
- Validasi durasi video sebelum proses -> tidak buang waktu GPU untuk input kelewat panjang
- Config validation dengan pesan error jelas + default aman untuk key baru
- Background cleanup job lama -> disk tidak numpuk
- Opsional auth di Gradio + concurrency cap yang jelas

=== PHASE A (migrasi hybrid cloud) ===
- STT backend sekarang bisa dipilih via config `ai.stt_backend`: "groq" (cloud, BARU)
  atau "whisper" (lokal/GPU, LAMA - tetap dipertahankan untuk rollback & perbandingan
  selama masa verifikasi). Kontrak output transkrip (format "[start.00s - end.00s] text"
  per baris) SAMA persis di kedua backend, jadi chunking/analisis di bawahnya
  tidak perlu berubah sama sekali untuk phase ini.
- LLM backend untuk analisis (`ai.llm_backend`) bisa "gemini", "groq", atau "ollama".
  Gemini dan Groq sama-sama pakai jalur full-transcript single-call (fallback ke
  chunking kalau transkrip terlalu panjang) - Ollama tetap chunked dari awal (lama).
- Saat backend = "groq": model Whisper lokal TIDAK dimuat ke GPU sama sekali (hemat
  GPU/RAM sejak awal start aplikasi), audio diekstrak dulu (mono/16kHz/kbps kecil)
  baru dikirim ke Groq Whisper API.
"""

import gradio as gr
import os
import json
import subprocess
import yaml
import logging
import hashlib
import shutil
import threading
import time
import uuid
import gc
import math
import re
from pathlib import Path
from typing import List, Tuple, Dict, Optional
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor, as_completed

# PENTING: import torch SEBELUM faster_whisper/ctranslate2.
# faster-whisper (ctranslate2) dan ultralytics/YOLO (torch) sama-sama bawa
# cuDNN sendiri-sendiri. Di Windows, DLL cuDNN yang pertama kali di-load ke
# proses itu yang dipakai seterusnya oleh semua library lain. Kalau ctranslate2
# load duluan (versi cuDNN lebih lama), torch belakangan bisa gagal cari symbol
# seperti "cudnnGetLibConfig" (baru ada di cuDNN 8.9+). Import torch lebih awal
# supaya cuDNN versi torch (lebih baru) yang dipakai duluan - ctranslate2 pada
# umumnya tetap kompatibel jalan di atas cuDNN yang lebih baru.
try:
    import torch  # noqa: F401  (sengaja tidak dipakai langsung di sini)
except ImportError:
    pass

from faster_whisper import WhisperModel
import ollama
from pydantic import BaseModel, Field
import yt_dlp

# ==========================================
# 1. LOGGING
# ==========================================
LOG_PATH = Path(__file__).parent / "clipsai.log"
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - [%(threadName)s] - %(message)s',
    handlers=[
        logging.FileHandler(LOG_PATH, encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ==========================================
# 2. CONFIGURATION (dengan validasi)
# ==========================================
CONFIG_PATH = Path(__file__).parent / "config.yaml"

REQUIRED_CONFIG_KEYS = {
    "ai": ["whisper_model", "ollama_model", "temperature"],
    "app": ["output_dir", "server_host", "server_port"],
}


def load_config(path: Path) -> dict:
    """Load config.yaml dengan validasi key wajib + default aman untuk fitur baru."""
    if not path.exists():
        raise FileNotFoundError(
            f"config.yaml tidak ditemukan di {path}. "
            f"Minimal harus punya struktur: {REQUIRED_CONFIG_KEYS}"
        )

    with open(path, 'r', encoding='utf-8') as f:
        cfg = yaml.safe_load(f) or {}

    missing = []
    for section, keys in REQUIRED_CONFIG_KEYS.items():
        if section not in cfg:
            missing.append(section)
            continue
        for k in keys:
            if k not in cfg[section]:
                missing.append(f"{section}.{k}")
    if missing:
        raise KeyError(
            f"config.yaml kekurangan key wajib: {missing}. "
            f"Cek kembali file config.yaml Anda."
        )

    # Default untuk fitur-fitur baru (tidak wajib ada di config lama, biar backward-compatible)
    cfg["ai"].setdefault("max_parallel_chunks", 2)       # jumlah chunk yang dianalisis Ollama bersamaan
    cfg["ai"].setdefault("ollama_retries", 3)             # retry kalau ollama.chat gagal
    cfg["ai"].setdefault("ollama_retry_base_seconds", 2)  # exponential backoff basis
    cfg["ai"].setdefault("vad_filter", True)              # skip silence di Whisper
    cfg["app"].setdefault("max_video_minutes", 180)       # tolak video lebih dari ini
    cfg["app"].setdefault("max_concurrent_jobs", 1)       # hard cap job bersamaan (proteksi GPU)
    cfg["app"].setdefault("cut_workers", 3)               # paralel ffmpeg cutting
    cfg["app"].setdefault("cache_transcripts", True)      # cache hasil transkripsi
    cfg["app"].setdefault("cache_max_age_hours", 24)      # umur maksimal job/cache sebelum dibersihkan
    cfg["app"].setdefault("auth_username", None)          # opsional: proteksi akses Gradio
    cfg["app"].setdefault("auth_password", None)

    # --- PHASE A: Groq cloud STT (opsional, default aktif untuk pengujian) ---
    cfg["ai"].setdefault("stt_backend", "groq")           # "groq" (cloud, baru) atau "whisper" (lokal, lama)
    cfg["ai"].setdefault("groq_model", "whisper-large-v3")
    cfg["ai"].setdefault("groq_language", "id")           # bahasa transkrip (kosongkan/None utk auto-detect)
    cfg["ai"].setdefault("groq_timeout_seconds", 60)
    cfg["ai"].setdefault("groq_retries", 3)
    cfg["ai"].setdefault("groq_retry_base_seconds", 2)
    cfg["ai"].setdefault("audio_extract_bitrate_kbps", 64)  # 32-64 kbps sesuai requirement
    # Model Groq untuk analisis (LLM chat, BUKAN whisper/STT) - dipakai kalau llm_backend="groq"
    cfg["ai"].setdefault("groq_llm_model", "llama-3.3-70b-versatile")

    # --- PHASE B: Gemini cloud analysis (opsional, default aktif untuk pengujian) ---
    cfg["ai"].setdefault("llm_backend", "gemini")           # "gemini" (cloud, baru) atau "ollama" (lokal, lama)
    cfg["ai"].setdefault("gemini_model", "gemini-2.5-flash-lite")
    cfg["ai"].setdefault("gemini_timeout_seconds", 90)
    cfg["ai"].setdefault("gemini_retries", 3)
    cfg["ai"].setdefault("gemini_retry_base_seconds", 2)
    # Kalau transkrip lebih panjang dari ini (karakter), fallback otomatis ke chunking
    # (tetap pakai Gemini per-chunk) - jaga-jaga untuk video sangat panjang yang
    # berisiko melebihi context/output limit sekali panggil.
    cfg["ai"].setdefault("gemini_max_chars_single_call", 100000)

    # Groq (llama-3.3-70b-versatile di tier on_demand) TPM-nya JAUH lebih kecil dari
    # Gemini (12.000 token/menit vs Gemini yang jauh lebih longgar) - JANGAN pakai
    # threshold single-call yang sama dengan Gemini, itu yang bikin transkrip 81rb
    # karakter (~47rb token) ditembak sekali panggil dan pasti kena 413 "too large".
    cfg["ai"].setdefault("groq_max_chars_single_call", 7000)   # ~4300 token, masih aman + lebih sedikit chunk
    cfg["ai"].setdefault("groq_tpm_limit", 12000)              # sesuaikan kalau tier Groq kamu beda
    cfg["ai"].setdefault("groq_tpm_safety_margin", 0.8)        # sisakan 20% headroom, jangan mepet limit
    # Kalau budget TPM Groq diperkirakan butuh nunggu lebih lama dari ini, JANGAN nunggu -
    # langsung lempar ke backend lain (Gemini/Ollama) di chain fallback. Tanpa batas ini,
    # 1 chunk bisa bikin proses macet ~60 detik nunggu window TPM reset, padahal backend
    # lain sanggup jalan sekarang juga.
    cfg["ai"].setdefault("groq_rate_limit_max_wait_seconds", 12)

    return cfg


config = load_config(CONFIG_PATH)

WHISPER_MODEL_SIZE = config['ai']['whisper_model']
DEFAULT_OLLAMA_MODEL = config['ai']['ollama_model']
TEMPERATURE = config['ai']['temperature']
MAX_PARALLEL_CHUNKS = config['ai']['max_parallel_chunks']
OLLAMA_RETRIES = config['ai']['ollama_retries']
OLLAMA_RETRY_BASE = config['ai']['ollama_retry_base_seconds']
VAD_FILTER = config['ai']['vad_filter']

OUTPUT_DIR = Path(config['app']['output_dir'])
MAX_VIDEO_MINUTES = config['app']['max_video_minutes']
MAX_CONCURRENT_JOBS = config['app']['max_concurrent_jobs']
CUT_WORKERS = config['app']['cut_workers']
CACHE_TRANSCRIPTS = config['app']['cache_transcripts']
CACHE_MAX_AGE_HOURS = config['app']['cache_max_age_hours']
AUTH_USERNAME = config['app']['auth_username']
AUTH_PASSWORD = config['app']['auth_password']

STT_BACKEND = config['ai']['stt_backend']
GROQ_MODEL = config['ai']['groq_model']
GROQ_LANGUAGE = config['ai']['groq_language']
GROQ_TIMEOUT_SECONDS = config['ai']['groq_timeout_seconds']
GROQ_RETRIES = config['ai']['groq_retries']
GROQ_RETRY_BASE = config['ai']['groq_retry_base_seconds']
AUDIO_EXTRACT_BITRATE_KBPS = config['ai']['audio_extract_bitrate_kbps']
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")  # sengaja TIDAK dari config.yaml - jangan commit secret
GROQ_LLM_MODEL = config['ai']['groq_llm_model']

LLM_BACKEND = config['ai']['llm_backend']
GEMINI_MODEL = config['ai'].get('gemini_model', 'gemini-1.5-flash')
GEMINI_TIMEOUT_SECONDS = config['ai']['gemini_timeout_seconds']
GEMINI_RETRIES = config['ai']['gemini_retries']
GEMINI_RETRY_BASE = config['ai']['gemini_retry_base_seconds']
GEMINI_MAX_CHARS_SINGLE_CALL = config['ai']['gemini_max_chars_single_call']
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")  # sengaja TIDAK dari config.yaml - jangan commit secret
GROQ_MAX_CHARS_SINGLE_CALL = config['ai']['groq_max_chars_single_call']
GROQ_TPM_LIMIT = config['ai']['groq_tpm_limit']
GROQ_TPM_SAFETY_MARGIN = config['ai']['groq_tpm_safety_margin']
GROQ_RATE_LIMIT_MAX_WAIT_SECONDS = config['ai']['groq_rate_limit_max_wait_seconds']

if STT_BACKEND not in ("groq", "whisper"):
    raise ValueError(
        f"ai.stt_backend tidak dikenal: '{STT_BACKEND}'. Pilih 'groq' (cloud) atau 'whisper' (lokal)."
    )
if STT_BACKEND == "groq" and not GROQ_API_KEY:
    raise EnvironmentError(
        "ai.stt_backend='groq' tapi environment variable GROQ_API_KEY belum di-set. "
        "Set GROQ_API_KEY sebelum menjalankan app, atau ganti ai.stt_backend ke 'whisper' "
        "di config.yaml untuk sementara memakai model lokal."
    )

if LLM_BACKEND not in ("gemini", "ollama", "groq"):
    raise ValueError(
        f"ai.llm_backend tidak dikenal: '{LLM_BACKEND}'. Pilih 'gemini' (cloud), 'groq' (cloud), atau 'ollama' (lokal)."
    )
if LLM_BACKEND == "gemini" and not GEMINI_API_KEY:
    raise EnvironmentError(
        "ai.llm_backend='gemini' tapi environment variable GEMINI_API_KEY belum di-set. "
        "Set GEMINI_API_KEY sebelum menjalankan app, atau ganti ai.llm_backend ke 'ollama' "
        "di config.yaml untuk sementara memakai model lokal."
    )
if LLM_BACKEND == "groq" and not GROQ_API_KEY:
    raise EnvironmentError(
        "ai.llm_backend='groq' tapi environment variable GROQ_API_KEY belum di-set. "
        "Set GROQ_API_KEY sebelum menjalankan app, atau ganti ai.llm_backend ke 'ollama' "
        "di config.yaml untuk sementara memakai model lokal."
    )

OUTPUT_DIR.mkdir(exist_ok=True, parents=True)
CACHE_DIR = OUTPUT_DIR / "_transcript_cache"
CACHE_DIR.mkdir(exist_ok=True)
JOBS_DIR = OUTPUT_DIR / "clips"  # semua hasil job disimpan di sini, root output_clips tetap bersih
JOBS_DIR.mkdir(exist_ok=True)

# ==========================================
# 3. CONTENT TYPE PROFILES (unchanged - domain logic sudah tepat)
# ==========================================
CONTENT_PROFILES = {
    "Dakwah": {
        "chunk_size": 12000,
        "overlap": 1500,
        "face_interval": 25,
        "smoothing": 0.02,
        "clips_per_chunk": 2,
        "prompt_style": "dakwah",
        "description": "Video ceramah, kajian, tausiyah"
    },
    "Podcast": {
        "chunk_size": 8000,
        "overlap": 2000,
        "face_interval": 10,
        "smoothing": 0.04,
        "clips_per_chunk": 3,
        "prompt_style": "podcast",
        "description": "Podcast, interview, diskusi"
    },
    "Lainnya": {
        "chunk_size": 10000,
        "overlap": 2000,
        "face_interval": 15,
        "smoothing": 0.03,
        "clips_per_chunk": 2,
        "prompt_style": "general",
        "description": "Konten lainnya (motivasi, edukasi, dll)"
    }
}

# ==========================================
# 3b. DURATION PRESETS (pengganti input "jumlah klip" manual)
# ==========================================
# User memilih target DURASI klip, bukan lagi jumlah klip. Jumlah klip yang
# dihasilkan dihitung otomatis dari panjang video sumber (lihat estimate_num_clips).
DURATION_PRESETS = {
    "30-60 detik (cepat, padat)": (30, 60),
    "60-90 detik (standar)": (60, 90),
    "90-180 detik (mendalam)": (90, 180),
    "Mix (variasi durasi 20-180 detik)": (20, 180),
    "Auto (AI tentukan durasi terbaik)": None,  # None = AI bebas pilih durasi per momen
}
DEFAULT_DURATION_PRESET = "Mix (variasi durasi 20-180 detik)"

MIN_CLIPS_AUTO = 3   # minimal klip yang dibuat walau video pendek
MAX_CLIPS_AUTO = 10  # harus <= MAX_CLIPS (jumlah slot UI), dibatasi lebih jauh di bawah


def estimate_num_clips(video_duration_seconds: Optional[float], min_dur: int, max_dur: int) -> int:
    """Perkirakan berapa klip yang masuk akal dibuat dari panjang video sumber,
    supaya user tidak perlu mengatur jumlah klip secara manual.

    Aturan sederhana: asumsikan tiap klip "memakan" kira-kira 2.5x rata-rata
    durasi target dari video sumber (video sumber jauh lebih panjang dari total
    durasi klip karena tidak semua bagian video layak jadi klip viral).
    """
    if not video_duration_seconds or video_duration_seconds <= 0:
        return MIN_CLIPS_AUTO

    avg_clip_len = (min_dur + max_dur) / 2
    raw_estimate = video_duration_seconds / (avg_clip_len * 2.5)
    return int(max(MIN_CLIPS_AUTO, min(MAX_CLIPS_AUTO, round(raw_estimate))))


# ==========================================
# 4. GLOBAL MODEL LOADING (+ lock untuk thread-safety)
# ==========================================
_whisper_lock = threading.Lock()
_job_semaphore = threading.Semaphore(MAX_CONCURRENT_JOBS)

whisper_model = None
if STT_BACKEND == "whisper":
    logger.info(f"STT backend = 'whisper' (lokal). Loading Whisper model ({WHISPER_MODEL_SIZE}) ke GPU...")
    try:
        whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device="cuda", compute_type="float16")
        logger.info("Whisper model loaded to GPU successfully")
    except Exception as e:
        logger.warning(f"Failed to load to GPU: {e}. Falling back to CPU.")
        whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device="cpu", compute_type="int8")
else:
    logger.info(
        f"STT backend = 'groq' (cloud, model={GROQ_MODEL}). "
        "Whisper lokal TIDAK dimuat - GPU/RAM lebih hemat."
    )


@lru_cache(maxsize=1)
def get_video_encoder() -> str:
    """Deteksi sekali di awal apakah NVENC (hardware encoder) tersedia. Jauh lebih cepat dari libx264."""
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=10
        )
        if "h264_nvenc" in result.stdout:
            logger.info("Hardware encoder NVENC terdeteksi, akan dipakai untuk rendering.")
            return "h264_nvenc"
    except Exception as e:
        logger.warning(f"Gagal cek ffmpeg encoders: {e}")
    logger.info("NVENC tidak tersedia, fallback ke libx264 (CPU, multi-thread).")
    return "libx264"


def get_video_duration_seconds(path: str) -> Optional[float]:
    """Cek durasi video via ffprobe sebelum proses berat dimulai."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=15
        )
        return float(result.stdout.strip())
    except Exception as e:
        logger.warning(f"Tidak bisa membaca durasi video via ffprobe: {e}")
        return None


# ==========================================
# 4b. GROQ CLOUD TRANSCRIPTION (Phase A)
# ==========================================
def extract_audio_for_stt(source_file: str, out_path: str) -> bool:
    """Ekstrak audio saja dari video sumber: mono, 16kHz, bitrate kecil (32-64kbps).

    Kenapa: API STT cloud (Groq) hanya butuh audio, bukan video. File audio jauh
    lebih kecil dari video asli -> upload lebih cepat, lebih murah, dan tidak perlu
    membaca/decode video sama sekali di tahap ini.
    """
    try:
        subprocess.run([
            "ffmpeg", "-y",
            "-i", source_file,
            "-vn",                                          # buang video, audio saja
            "-ac", "1",                                      # mono
            "-ar", "16000",                                  # 16 kHz
            "-c:a", "libmp3lame", "-b:a", f"{AUDIO_EXTRACT_BITRATE_KBPS}k",
            out_path
        ], capture_output=True, check=True, timeout=120)
        return True
    except subprocess.CalledProcessError as e:
        err_text = e.stderr.decode(errors='ignore')[-500:] if e.stderr else str(e)
        logger.error(f"Ekstraksi audio gagal: {err_text}")
        return False
    except Exception as e:
        logger.error(f"Ekstraksi audio gagal: {e}")
        return False


def transcribe_with_groq(audio_path: str, job_id: str) -> Optional[str]:
    """Transkripsi via Groq Whisper API, dengan retry + exponential backoff + timeout.

    PENTING: return transkrip dalam format yang SAMA persis dengan jalur Whisper lokal
    ("[start.00s - end.00s] text" per baris), supaya SmartChunkProcessor dan seluruh
    pipeline analisis di bawahnya tidak perlu tahu/peduli backend STT mana yang dipakai.
    Return None kalau gagal permanen setelah semua retry (bukan raise), supaya caller
    bisa menangani dengan pesan error yang jelas ke user - konsisten dengan pola error
    handling yang sudah dipakai di analyze_chunk() dan _cut_clip().

    Groq API membatasi ukuran file per-request (25MB di free tier, 100MB di dev tier).
    Video panjang (app ini mengizinkan sampai MAX_VIDEO_MINUTES) bisa menghasilkan file
    audio yang melebihi batas itu meskipun sudah di-ekstrak dengan bitrate kecil - kalau
    itu terjadi, audio dipecah dulu jadi beberapa bagian via ffmpeg (masing-masing pasti
    di bawah limit), ditranskrip terpisah, lalu timestamp tiap bagian digeser sesuai
    posisi aslinya di audio penuh sebelum digabung jadi satu transkrip utuh.
    """
    from groq import Groq  # import lokal: hanya dibutuhkan kalau backend ini aktif dipakai

    # Free tier Groq: 25MB. Pakai 24MB sebagai batas aman (beri margin) supaya tidak
    # mepet pas boundary karena estimasi bitrate ffmpeg tidak selalu 100% presisi.
    GROQ_SAFE_FILE_LIMIT_BYTES = 24 * 1024 * 1024

    client = Groq(api_key=GROQ_API_KEY, timeout=GROQ_TIMEOUT_SECONDS)

    def _transcribe_one_file(path: str, label: str) -> Optional[List[str]]:
        """Transkripsi SATU file (di bawah limit ukuran), retry seperti biasa.
        Return list baris "[start.00s - end.00s] text" dengan timestamp RELATIF
        ke awal file ini (belum di-offset), atau None kalau gagal permanen."""
        last_error = None
        for attempt in range(1, GROQ_RETRIES + 1):
            try:
                with open(path, "rb") as f:
                    response = client.audio.transcriptions.create(
                        file=(os.path.basename(path), f.read()),
                        model=GROQ_MODEL,
                        language=GROQ_LANGUAGE or None,
                        response_format="verbose_json",
                    )

                segments = getattr(response, "segments", None)
                if not segments:
                    raise ValueError(
                        "Response Groq tidak berisi 'segments' (butuh response_format=verbose_json)."
                    )

                lines = []
                for seg in segments:
                    # SDK Groq bisa mengembalikan segment sebagai dict ATAU objek ber-atribut
                    # tergantung versi - handle keduanya supaya tidak rapuh ke perubahan minor.
                    seg_start = seg["start"] if isinstance(seg, dict) else seg.start
                    seg_end = seg["end"] if isinstance(seg, dict) else seg.end
                    seg_text = seg["text"] if isinstance(seg, dict) else seg.text
                    lines.append((seg_start, seg_end, seg_text.strip()))

                logger.info(f"[{job_id}] Groq transkripsi {label} selesai (attempt {attempt})")
                return lines

            except Exception as e:
                last_error = e
                wait = min(GROQ_RETRY_BASE ** attempt, 20)
                logger.warning(f"[{job_id}] Groq {label} attempt {attempt}/{GROQ_RETRIES} gagal: {e}. Retry dalam {wait}s")
                if attempt < GROQ_RETRIES:
                    time.sleep(wait)

        logger.error(f"[{job_id}] Groq transkripsi {label} gagal permanen setelah {GROQ_RETRIES}x percobaan: {last_error}")
        return None

    file_size = os.path.getsize(audio_path)

    if file_size <= GROQ_SAFE_FILE_LIMIT_BYTES:
        # Jalur umum: file di bawah limit, kirim langsung tanpa chunking.
        lines = _transcribe_one_file(audio_path, label="(single file)")
        if lines is None:
            return None
        transcript = "\n".join(f"[{s:.2f}s - {e:.2f}s] {t}" for s, e, t in lines) + "\n"
        return transcript

    # --- File melebihi limit Groq: pecah jadi beberapa bagian ---
    logger.warning(f"[{job_id}] Audio {file_size / 1024 / 1024:.1f}MB melebihi limit Groq "
                    f"({GROQ_SAFE_FILE_LIMIT_BYTES / 1024 / 1024:.0f}MB) -> memecah jadi beberapa bagian")

    # Hitung durasi per-bagian dari bitrate ekstraksi supaya tiap bagian pasti di bawah limit.
    bytes_per_second = (AUDIO_EXTRACT_BITRATE_KBPS * 1000) / 8
    segment_seconds = max(60, int((GROQ_SAFE_FILE_LIMIT_BYTES / bytes_per_second) * 0.9))  # 10% margin tambahan

    chunk_dir = Path(audio_path).parent / f"{Path(audio_path).stem}_chunks"
    chunk_dir.mkdir(exist_ok=True)
    chunk_pattern = str(chunk_dir / "part_%03d.mp3")

    try:
        subprocess.run([
            "ffmpeg", "-y",
            "-i", audio_path,
            "-f", "segment",
            "-segment_time", str(segment_seconds),
            "-c", "copy",  # audio sudah dalam format target, tidak perlu re-encode lagi
            "-reset_timestamps", "1",
            chunk_pattern
        ], capture_output=True, check=True, timeout=300)
    except subprocess.CalledProcessError as e:
        err_text = e.stderr.decode(errors='ignore')[-500:] if e.stderr else str(e)
        logger.error(f"[{job_id}] Gagal memecah audio jadi beberapa bagian: {err_text}")
        shutil.rmtree(chunk_dir, ignore_errors=True)
        return None

    chunk_files = sorted(chunk_dir.glob("part_*.mp3"))
    if not chunk_files:
        logger.error(f"[{job_id}] Pemecahan audio tidak menghasilkan file bagian apapun.")
        shutil.rmtree(chunk_dir, ignore_errors=True)
        return None

    logger.info(f"[{job_id}] Audio dipecah jadi {len(chunk_files)} bagian (~{segment_seconds}s/bagian)")

    all_lines: List[str] = []
    cumulative_offset = 0.0
    try:
        for idx, chunk_path in enumerate(chunk_files):
            lines = _transcribe_one_file(str(chunk_path), label=f"bagian {idx + 1}/{len(chunk_files)}")
            if lines is None:
                # Satu bagian gagal permanen -> gagalkan semuanya, jangan kirim transkrip
                # yang bolong ke tahap analisis (lebih baik gagal jelas daripada diam-diam
                # kehilangan sebagian isi video).
                return None

            for seg_start, seg_end, seg_text in lines:
                all_lines.append(f"[{seg_start + cumulative_offset:.2f}s - {seg_end + cumulative_offset:.2f}s] {seg_text}")

            # Durasi ASLI bagian ini (via ffprobe) dipakai buat geser offset bagian berikutnya -
            # lebih presisi daripada asumsi semua bagian persis segment_seconds (bagian
            # terakhir hampir pasti lebih pendek dari itu).
            actual_duration = get_video_duration_seconds(str(chunk_path))
            cumulative_offset += actual_duration if actual_duration is not None else segment_seconds
    finally:
        shutil.rmtree(chunk_dir, ignore_errors=True)

    transcript = "\n".join(all_lines) + "\n"
    logger.info(f"[{job_id}] Groq transkripsi (chunked) selesai: {len(transcript)} karakter dari {len(chunk_files)} bagian")
    return transcript


# ==========================================
# 5. AI SCHEMA
# ==========================================
class Clip(BaseModel):
    title: str = Field(description="Judul pendek dan menarik untuk clip ini, maksimal 10 kata, gaya clickbait yang jujur (bukan menyesatkan)")
    reason: str = Field(description="Reason why this clip is viral-worthy")
    score: int = Field(description="Viral potential score (1-100)")
    start_time: float = Field(description="Start time in seconds")
    end_time: float = Field(description="End time in seconds")
    caption: str = Field(description="Caption siap-pakai untuk Instagram Reels/TikTok dalam Bahasa Indonesia: hook kuat di baris pertama, body singkat dengan line break, CTA di akhir, ditutup 3-5 hashtag relevan di baris terpisah")


class VideoAnalysis(BaseModel):
    clips: List[Clip] = Field(description="List of viral clip moments")


@lru_cache(maxsize=16)
def get_schema_with_min_items(min_clips: int) -> dict:
    """
    Bangun JSON schema dengan `minItems` pada field `clips`.

    Kenapa ini penting: kalau cuma pakai VideoAnalysis.model_json_schema() biasa,
    Ollama (constrained/grammar decoding) akan berhenti begitu array `clips` sudah
    VALID secara skema - yaitu begitu ada 1 item saja. Instruksi teks "wajib N klip"
    di prompt kalah oleh skema yang secara teknis mengizinkan array kosong/pendek.
    Dengan minItems eksplisit, decoder dipaksa terus generate sampai jumlah item
    terpenuhi, baru boleh menutup array.
    Di-cache karena skema per angka min_clips selalu sama, tidak perlu dibangun ulang.
    PENTING: parameter `format` di ollama.chat() butuh dict (bukan string JSON) -
    kalau di-json.dumps() dulu, ollama client akan menolaknya (literal_error/dict_type).
    """
    schema = VideoAnalysis.model_json_schema()
    schema["properties"]["clips"]["minItems"] = min_clips
    return schema


@lru_cache(maxsize=16)
def get_gemini_schema_with_min_items(min_clips: int) -> dict:
    """
    Bangun schema untuk Gemini response_schema, dengan field Clip di-inline langsung
    (BUKAN diturunkan dari VideoAnalysis.model_json_schema()).

    Kenapa harus terpisah dari versi Ollama:
    1. Pydantic v2 menghasilkan schema nested model (Clip di dalam VideoAnalysis)
       sebagai referensi "$defs"/"$ref". Gemini MENOLAKNYA ("Unknown field: $defs").
       Solusi: definisikan field Clip langsung di "items", tanpa $ref.
    2. Package google-generativeai (SDK lama, sudah deprecated tapi masih dipakai
       di sini) TERNYATA JUGA menolak "minItems" pada schema array - errornya:
       "Unknown field for Schema: minItems". Beda dengan Ollama yang menerimanya.
       Jadi, TIDAK SEPERTI get_schema_with_min_items() (Ollama), di sini jumlah klip
       TIDAK dipaksa lewat schema - hanya lewat instruksi teks di prompt ("WAJIB
       kembalikan TEPAT {num_clips} klip..." - sudah ada di semua PROMPT_TEMPLATES).
       Ini lebih lemah dari trik minItems, tapi pipeline sudah punya fallback untuk
       kasus AI mengembalikan lebih sedikit dari yang diminta (lihat select_best_clips()
       dan oversampling di pemanggil), jadi tidak fatal kalau sesekali kurang.

    `min_clips` tetap jadi parameter (bukan dihapus) supaya cache key & pemanggil
    tidak perlu berubah, meski isinya sekarang identik untuk semua nilai.
    """
    return {
        "type": "object",
        "properties": {
            "clips": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "reason": {"type": "string"},
                        "score": {"type": "integer"},
                        "start_time": {"type": "number"},
                        "end_time": {"type": "number"},
                        "caption": {"type": "string"},
                    },
                    "required": ["title", "reason", "score", "start_time", "end_time", "caption"],
                },
            },

        },
        "required": ["clips"],
    }


# ==========================================
# 6. PROMPT TEMPLATES (Content-Aware)
# ==========================================
# Aturan struktur caption viral, dipakai bersama di semua gaya konten. Dipisah
# supaya konsisten dan gampang di-tuning tanpa mengubah 3 template sekaligus.
VIRAL_CAPTION_RULES = """
ATURAN WAJIB UNTUK FIELD "caption" (mengikuti best practice Instagram Reels & TikTok):
- Baris pertama = hook kuat yang bikin orang berhenti scroll (pertanyaan/pernyataan mengejutkan terkait isi klip), JANGAN basa-basi pembuka
- Body singkat (1-3 kalimat), pakai line break (\\n\\n) antar bagian supaya enak dibaca, JANGAN satu paragraf panjang
- Total teks caption (sebelum hashtag) idealnya di bawah ~150 karakter, supaya tidak terpotong "...more" di Instagram
- Tutup dengan 1 baris call-to-action singkat (contoh: "Save biar gak lupa!", "Share ke yang butuh dengar ini")
- Hashtag: TEPAT 3-5, taruh di baris terpisah paling akhir, campur 1-2 hashtag besar/umum + sisanya spesifik/niche sesuai isi klip
- Maksimal 1-2 emoji, taruh di hook atau CTA, jangan berlebihan
"""

PROMPT_TEMPLATES = {
    "dakwah": """
Anda adalah ahli konten viral untuk video dakwah/kajian Islam.
Dari bagian transkrip ini, temukan {num_clips} momen paling menyentuh dan viral.

CIRI MOMEN VIRAL DAKWAH:
- Penjelasan yang menyentuh hati dan membuat menangis
- Storytelling tentang Nabi, Sahabat, atau kisah inspiratif
- Peringatan tentang akhirat yang menggetarkan
- Nasihat tentang sabar, syukur, atau taubat
- {duration_instruction}

Untuk setiap klip, buat juga:
- title: judul pendek (maks 10 kata) yang menarik perhatian, sesuai isi klip
- caption: nada dakwah yang santun (misal hashtag #dakwah #kajianislam), TETAP ikuti aturan struktur di bawah ini:
{viral_caption_rules}

WAJIB kembalikan TEPAT {num_clips} klip berbeda dari chunk ini (bukan kurang), meskipun ada momen yang skor viralnya tidak terlalu tinggi - tetap sertakan momen terbaik yang tersedia.

Kirim HASIL dalam format JSON:
{{"clips": [{{"title": "Rahasia Sedekah yang Jarang Diketahui", "reason": "Penjelasan tentang keutamaan sedekah yang menyentuh hati", "score": 95, "start_time": 125.5, "end_time": 180.0, "caption": "Ternyata sedekah punya keutamaan ini... 🤲\\n\\n#dakwah #kajianislam #sedekah #hijrah #muslimah"}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
""",

    "podcast": """
Anda adalah ahli konten viral untuk podcast dan interview.
Dari bagian transkrip ini, temukan {num_clips} momen paling engaging dan berpotensi viral.

PENTING: Podcast punya banyak gaya - ada yang serius/informatif, santai/lucu, sharing/curhat,
atau memang penuh perdebatan. JANGAN hanya cari momen konflik/kontroversi. Nilai tiap momen
berdasarkan seberapa MENARIK ia berdiri sendiri untuk penonton short-form, dari kategori manapun:

CIRI MOMEN VIRAL PODCAST (semua kategori ini sama validnya, pilih yang paling kuat di chunk ini):
- Insight atau penjelasan berharga yang disampaikan dengan jelas dan padat
- Cerita personal yang menarik, lucu, mengejutkan, atau menyentuh
- Tips/nasihat praktis yang bisa langsung dipakai penonton
- Chemistry natural antar pembicara: banyolan, obrolan santai yang asik didengar
- Jawaban spontan yang jujur atau reflektif
- Debat atau perbedaan pendapat yang hangat (KALAU memang ada di chunk ini - bukan wajib)
- Pertanyaan/pernyataan pembuka yang bikin penasaran (hook kuat)
- {duration_instruction}

Kalau chunk ini isinya diskusi santai tanpa konflik, itu TETAP BISA jadi klip viral yang bagus -
jangan lewatkan momen informatif/menarik hanya karena tidak ada perdebatan.

Untuk setiap klip, buat juga:
- title: judul pendek (maks 10 kata) yang menarik perhatian, sesuai isi klip
- caption: ikuti aturan struktur di bawah ini:
{viral_caption_rules}

WAJIB kembalikan TEPAT {num_clips} klip berbeda dari chunk ini (bukan kurang), meskipun ada momen yang skor viralnya tidak terlalu tinggi - tetap sertakan momen terbaik yang tersedia.

Kirim HASIL dalam format JSON:
{{"clips": [{{"title": "Trik ChatGPT yang Bikin Konten Auto Viral", "reason": "Pembicara menjelaskan insight praktis tentang investasi dengan analogi yang mudah dipahami", "score": 92, "start_time": 125.5, "end_time": 180.0, "caption": "Ini trik yang jarang dibagikan podcaster lain 👀\\n\\n#podcast #contentcreator #tips #viral #fyp"}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
""",

    "general": """
Anda adalah ahli konten viral TikTok/Reels.
Dari bagian transkrip ini, temukan {num_clips} momen terbaik.

CIRI MOMEN VIRAL:
- Hook kuat di awal (pertanyaan/provokasi)
- Emosi tinggi (marah, sedih, tertawa, terkejut)
- Informasi mengejutkan atau kontroversial
- {duration_instruction}

Untuk setiap klip, buat juga:
- title: judul pendek (maks 10 kata) yang menarik perhatian, sesuai isi klip
- caption: ikuti aturan struktur di bawah ini:
{viral_caption_rules}

WAJIB kembalikan TEPAT {num_clips} klip berbeda dari chunk ini (bukan kurang), meskipun ada momen yang skor viralnya tidak terlalu tinggi - tetap sertakan momen terbaik yang tersedia.

Kirim HASIL dalam format JSON:
{{"clips": [{{"title": "Fakta Mengejutkan yang Jarang Dibahas", "reason": "Pembicara menjelaskan fakta mengejutkan", "score": 90, "start_time": 125.5, "end_time": 180.0, "caption": "Kamu harus tahu ini... 😳\\n\\n#fyp #viral #edukasi #faktaunik #trending"}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
"""
}


# ==========================================
# 6b. GROQ TPM RATE LIMITER
# ==========================================
class _GroqRateLimiter:
    """
    Jaga akumulasi token yang dikirim ke Groq LLM tetap di bawah TPM (token-per-menit).

    Kenapa ini perlu, bukan cuma "kecilkan ukuran chunk": TPM itu limit AKUMULATIF
    dalam jendela 60 detik, bukan limit per-request. Jadi walau tiap chunk sudah kecil,
    kalau beberapa chunk ditembak paralel/berurutan cepat, totalnya tetap bisa lewat
    limit. Limiter ini melacak perkiraan token yang sudah "dipakai" dalam 60 detik
    terakhir, dan menunda panggilan berikutnya kalau akan bikin total lewat batas aman.

    Estimasi token dari jumlah karakter itu PERKIRAAN (bukan tokenizer asli) - dibuat
    sedikit konservatif (overestimate token) supaya tetap aman walau meleset.
    """

    def __init__(self, tpm_limit: int, safety_margin: float):
        self.safe_limit = max(500, int(tpm_limit * safety_margin))
        self.window_seconds = 60.0
        self._usage: List[Tuple[float, int]] = []  # [(timestamp, estimated_tokens), ...]
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        self._usage = [(t, tok) for t, tok in self._usage if t > cutoff]

    def acquire(self, estimated_tokens: int, label: str = "", max_wait: Optional[float] = None) -> None:
        with self._lock:
            # Kalau 1 request sendirian sudah lebih besar dari seluruh budget aman,
            # menunggu tidak akan pernah menolong - biarkan lewat (biar API yang tolak
            # dengan error yang jelas) daripada blocking selamanya.
            if estimated_tokens >= self.safe_limit:
                logger.warning(
                    f"[Groq-RateLimiter{(' ' + label) if label else ''}] Estimasi token request "
                    f"({estimated_tokens}) >= safe budget ({self.safe_limit}) - kemungkinan besar akan "
                    f"ditolak API karena ukuran, bukan soal waktu tunggu. Cek ukuran chunk."
                )
                now = time.time()
                self._prune(now)
                self._usage.append((now, estimated_tokens))
                return

            while True:
                now = time.time()
                self._prune(now)
                current_usage = sum(tok for _, tok in self._usage)
                if current_usage + estimated_tokens <= self.safe_limit:
                    self._usage.append((now, estimated_tokens))
                    return
                oldest_time = self._usage[0][0] if self._usage else now
                sleep_for = max(0.5, self.window_seconds - (now - oldest_time) + 0.5)

                # PENTING: kalau nunggu lebih lama dari max_wait, JANGAN nunggu - lempar
                # exception supaya caller (analyze_chunk_groq) bisa langsung menyerah dan
                # chain fallback pindah ke backend lain (Gemini/Ollama) yang budgetnya
                # masih longgar, alih-alih macet ~1 menit per chunk nunggu window reset.
                if max_wait is not None and sleep_for > max_wait:
                    raise TimeoutError(
                        f"Groq TPM budget penuh ({current_usage}/{self.safe_limit}), perlu tunggu "
                        f"~{sleep_for:.0f}s (> batas {max_wait:.0f}s) - alihkan ke backend lain"
                    )

                logger.info(
                    f"[Groq-RateLimiter{(' ' + label) if label else ''}] Budget TPM hampir habis "
                    f"({current_usage}/{self.safe_limit}) - menunggu {sleep_for:.1f}s..."
                )
                time.sleep(min(sleep_for, self.window_seconds))


_groq_rate_limiter = _GroqRateLimiter(tpm_limit=GROQ_TPM_LIMIT, safety_margin=GROQ_TPM_SAFETY_MARGIN)


def _estimate_groq_tokens(text: str) -> int:
    """Perkiraan konservatif token dari jumlah karakter (~1.6 char/token untuk teks
    Indonesia berdasarkan rasio yang terlihat di error Groq asli - dibulatkan ke bawah
    supaya estimasi token sedikit LEBIH BESAR dari kenyataan, bukan lebih kecil)."""
    return int(len(text) / 1.6)


# ==========================================
# 7. SMART CHUNKING + PARALLEL AI ANALYSIS
# ==========================================
class SmartChunkProcessor:
    """Memproses video panjang dengan Smart Chunking + retry + parallel analysis."""

    def __init__(self, max_chars_per_chunk: int, overlap_chars: int):
        self.max_chars = max_chars_per_chunk
        self.overlap = overlap_chars

    def split_transcript(self, transcript: str) -> List[Dict]:
        """Bagi transkrip menjadi chunks dengan overlap."""
        lines = transcript.split('\n')
        chunks = []
        current_chunk = ""
        current_start_time = 0

        for line in lines:
            if not line.strip():
                continue

            if not current_chunk:
                current_start_time = self._parse_timestamp(line, current_start_time)

            if len(current_chunk) + len(line) < self.max_chars:
                current_chunk += line + "\n"
            else:
                if current_chunk:
                    chunks.append({"text": current_chunk.strip(), "start_time": current_start_time})

                overlap_lines = current_chunk.split('\n')[-10:]
                current_chunk = '\n'.join(overlap_lines) + "\n" + line + "\n"
                current_start_time = self._parse_timestamp(overlap_lines[0] if overlap_lines else "", current_start_time)

        if current_chunk.strip():
            chunks.append({"text": current_chunk.strip(), "start_time": current_start_time})

        return chunks

    @staticmethod
    def _parse_timestamp(line: str, fallback: float) -> float:
        """Parse timestamp dari baris transkrip. Log warning (bukan silent) kalau format tidak sesuai."""
        try:
            timestamp_part = line.split(']')[0].replace('[', '')
            raw_value = timestamp_part.split(' - ')[0].strip()
            raw_value = raw_value[:-1] if raw_value.endswith('s') else raw_value  # buang suffix "s" (mis. "23.94s")
            return float(raw_value)
        except Exception:
            logger.warning(f"Gagal parse timestamp dari baris: '{line[:50]}...' - pakai fallback {fallback}")
            return fallback

    def analyze_chunk(self, chunk: Dict, chunk_num: int, total_chunks: int,
                       num_clips: int, prompt_style: str, duration_instruction: str) -> List[Dict]:
        """Analisis satu chunk dengan AI, dengan retry + exponential backoff."""
        prompt_template = PROMPT_TEMPLATES.get(prompt_style, PROMPT_TEMPLATES["general"])
        prompt = prompt_template.format(
            num_clips=num_clips,
            chunk_num=chunk_num,
            total_chunks=total_chunks,
            transcript=chunk['text'],
            duration_instruction=duration_instruction,
            viral_caption_rules=VIRAL_CAPTION_RULES,
        )

        last_error = None
        for attempt in range(1, OLLAMA_RETRIES + 1):
            try:
                # num_predict dinamis: makin banyak klip yang di-wajibkan (minItems),
                # makin banyak token yang dibutuhkan supaya JSON tidak terpotong di tengah.
                dynamic_num_predict = 512 + (650 * num_clips)

                response = ollama.chat(
                    model=DEFAULT_OLLAMA_MODEL,
                    messages=[{'role': 'user', 'content': prompt}],
                    format=get_schema_with_min_items(num_clips),
                    options={"temperature": TEMPERATURE, "num_ctx": 8192, "num_predict": dynamic_num_predict}
                )

                analysis = VideoAnalysis.model_validate_json(response['message']['content'])
                clips = [clip.model_dump() for clip in analysis.clips]

                for clip in clips:
                    clip['start_time'] += chunk['start_time']
                    clip['end_time'] += chunk['start_time']

                logger.info(f"Chunk {chunk_num}/{total_chunks}: {len(clips)} momen ditemukan (attempt {attempt})")
                return clips

            except Exception as e:
                last_error = e
                wait = min(OLLAMA_RETRY_BASE ** attempt, 20)
                logger.warning(f"Chunk {chunk_num} attempt {attempt}/{OLLAMA_RETRIES} gagal: {e}. Retry dalam {wait}s")
                if attempt < OLLAMA_RETRIES:
                    time.sleep(wait)

        logger.error(f"Chunk {chunk_num} gagal permanen setelah {OLLAMA_RETRIES}x percobaan: {last_error}")
        raise RuntimeError(f"Ollama gagal permanen: {last_error}") from last_error

    @staticmethod
    def _parse_gemini_error(e: Exception) -> Tuple[bool, float]:
        """Tentukan apakah error dari Gemini layak di-retry, dan berapa lama harus menunggu.

        Mengembalikan (should_retry, wait_seconds).
        - quota limit: 0 (kuota memang nol/permanen) atau model 404 NOT_FOUND -> JANGAN retry,
          request ulang cuma buang-buang panggilan API yang pasti gagal lagi.
        - 429 transient beneran -> retry, tapi tunggu sesuai retryDelay asli dari Google,
          bukan hitungan backoff sendiri yang bisa keburu nyerah sebelum quota reset.
        """
        msg = str(e)

        # Model tidak ditemukan/di-retire - percuma diulang, config harus dibetulkan.
        if "NOT_FOUND" in msg or "404" in msg:
            return False, 0

        # Kuota memang nol untuk model ini di project/API key ini - permanen, bukan sementara.
        if re.search(r'"quotaValue"\s*:\s*"0"', msg) or re.search(r"limit:\s*0\b", msg):
            return False, 0

        # 429 transient: ambil retryDelay asli dari Google kalau ada (format umum: "retryDelay": "48s").
        m = re.search(r"retryDelay['\"]?\s*:\s*['\"]?(\d+(?:\.\d+)?)", msg)
        if m:
            return True, float(m.group(1)) + 1  # +1s buffer kecil
        return True, GEMINI_RETRY_BASE

    def analyze_chunk_gemini(self, chunk: Dict, chunk_num: int, total_chunks: int, num_clips: int, prompt_style: str, duration_instruction: str) -> List[Dict]:
        """Menggunakan SDK google-genai modern. Model diambil dari config (ai.gemini_model) -
        JANGAN hardcode nama model di sini karena Google sering retire model lama
        (lihat _parse_gemini_error di bawah untuk deteksi model not-found/quota-0)."""
        from google import genai
        from google.genai import types

        prompt = PROMPT_TEMPLATES.get(prompt_style, PROMPT_TEMPLATES['general']).format(
            num_clips=num_clips,
            chunk_num=chunk_num,
            total_chunks=total_chunks,
            transcript=chunk['text'],
            duration_instruction=duration_instruction,
            viral_caption_rules=VIRAL_CAPTION_RULES,
        )

        # Inisialisasi client dari pustaka google-genai baru
        client = genai.Client(api_key=GEMINI_API_KEY)
        
        for attempt in range(1, GEMINI_RETRIES + 1):
            try:
                # Konfigurasi output terstruktur Pydantic native
                config = types.GenerateContentConfig(
                    temperature=TEMPERATURE,
                    response_mime_type="application/json",
                    response_schema=VideoAnalysis,
                    max_output_tokens=min(8192, 1024 + 700 * num_clips)
                )

                # SOLUSI BENAR: Menggunakan model utama yang dijamin aktif & gratis
                response = client.models.generate_content(
                    model=GEMINI_MODEL,  # Menggunakan variabel dinamis dari konfigurasi
                    contents=prompt,
                    config=config
                )

                if not response.text:
                    raise ValueError("Response dari Gemini kosong.")

                # Parsing data JSON secara aman melalui Pydantic
                analysis = VideoAnalysis.model_validate_json(response.text)
                clips = [clip.model_dump() for clip in analysis.clips]

                # Sinkronisasi koordinat waktu klip ke durasi video utama
                for clip in clips:
                    clip['start_time'] += chunk['start_time']
                    clip['end_time'] += chunk['start_time']

                logger.info(f"[Gemini] Berhasil memproses momen pada attempt {attempt}")
                return clips

            except Exception as e:
                should_retry, wait = self._parse_gemini_error(e)

                if not should_retry:
                    logger.error(
                        f"[Gemini] Error permanen (model tidak tersedia atau kuota 0), "
                        f"TIDAK retry lagi (hemat request): {e}"
                    )
                    break

                logger.warning(f"[Gemini] Attempt {attempt} gagal karena: {e}. Mengulang dalam {wait} detik...")
                if attempt < GEMINI_RETRIES:
                    time.sleep(wait)

        logger.error(f"[Gemini] Gagal memproses data secara permanen.")
        raise RuntimeError("Gemini gagal memproses chunk secara permanen")

    @staticmethod
    def _parse_groq_llm_error(e: Exception) -> Tuple[bool, float]:
        """Sama seperti _parse_gemini_error, tapi format pesan error Groq beda:
        - Model salah/decommissioned -> pesan mengandung 'decommission' atau 404 -> jangan retry.
        - Request KETERLALUAN BESAR (413 "Request too large"/"reduce your message size") ->
          JANGAN retry - ini bukan soal waktu, payload yang identik akan gagal lagi persis
          sama walau ditunggu berapa lama pun. Harus mengecilkan ukuran chunk, bukan retry.
        - Rate limit -> pesan mengandung 'Please try again in X.Ys.' -> retry, tunggu X.Ys asli
          dari Groq (bukan backoff sendiri).
        """
        msg = str(e)
        msg_lower = msg.lower()

        if "budget penuh" in msg_lower or isinstance(e, TimeoutError):
            # Sudah pasti akan gagal lagi kalau dicoba lagi di backend Groq yang sama
            # SEKARANG (budget window belum reset) - jangan buang retry, langsung serah
            # ke backend lain di chain fallback.
            return False, 0

        if "decommission" in msg_lower or "model_not_found" in msg_lower or "404" in msg:
            return False, 0

        if "request too large" in msg_lower or "reduce your message size" in msg_lower:
            logger.error(
                "[Groq-LLM] Request terlalu besar untuk TPM budget - retry TIDAK akan menolong "
                "(payload sama akan gagal lagi). Perlu chunk lebih kecil, cek config "
                "ai.groq_max_chars_single_call dan profile chunk_size."
            )
            return False, 0

        m = re.search(r"try again in (\d+(?:\.\d+)?)s", msg, re.IGNORECASE)
        if m:
            return True, float(m.group(1)) + 1
        return True, GROQ_RETRY_BASE

    def analyze_chunk_groq(self, chunk: Dict, chunk_num: int, total_chunks: int, num_clips: int, prompt_style: str, duration_instruction: str) -> List[Dict]:
        """Analisis pakai Groq chat completion (OpenAI-compatible API), model diambil dari
        config ai.groq_llm_model. Groq TIDAK mendukung schema-constrained decoding penuh
        seperti Ollama (format=schema) atau Gemini (response_schema) - hanya JSON mode
        (response_format={"type":"json_object"}) yang menjamin output valid JSON secara
        SINTAKS, tapi tidak menjamin field/struktur sesuai VideoAnalysis. Makanya validasi
        Pydantic di bawah tetap WAJIB ada, dan kegagalan validasi diperlakukan sebagai
        error biasa yang retry seperti kegagalan API lain.
        """
        from groq import Groq

        prompt = PROMPT_TEMPLATES.get(prompt_style, PROMPT_TEMPLATES['general']).format(
            num_clips=num_clips,
            chunk_num=chunk_num,
            total_chunks=total_chunks,
            transcript=chunk['text'],
            duration_instruction=duration_instruction,
            viral_caption_rules=VIRAL_CAPTION_RULES,
        )
        # JSON mode Groq tidak baca schema kita - instruksi format HARUS eksplisit di prompt
        # (mengandung kata "JSON" secara tekstual, syarat wajib dari Groq API).
        prompt += "\n\nPENTING: Jawab HANYA dengan JSON valid sesuai format di atas, tanpa teks lain."

        client = Groq(api_key=GROQ_API_KEY, timeout=GROQ_TIMEOUT_SECONDS)
        max_tokens_budget = min(8192, 1024 + 700 * num_clips)

        for attempt in range(1, GROQ_RETRIES + 1):
            try:
                # Tunggu kalau perlu supaya tidak lewat TPM budget (akumulasi 60 detik
                # terakhir dari SEMUA chunk, bukan cuma request ini sendiri).
                estimated_tokens = _estimate_groq_tokens(prompt) + max_tokens_budget
                _groq_rate_limiter.acquire(
                    estimated_tokens, label=f"chunk {chunk_num}/{total_chunks}",
                    max_wait=GROQ_RATE_LIMIT_MAX_WAIT_SECONDS,
                )

                response = client.chat.completions.create(
                    model=GROQ_LLM_MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=TEMPERATURE,
                    max_tokens=max_tokens_budget,
                    response_format={"type": "json_object"},
                )

                content = response.choices[0].message.content
                if not content:
                    raise ValueError("Response dari Groq kosong.")

                analysis = VideoAnalysis.model_validate_json(content)
                clips = [clip.model_dump() for clip in analysis.clips]

                for clip in clips:
                    clip['start_time'] += chunk['start_time']
                    clip['end_time'] += chunk['start_time']

                logger.info(f"[Groq-LLM] Berhasil memproses momen pada attempt {attempt}")
                return clips

            except Exception as e:
                should_retry, wait = self._parse_groq_llm_error(e)

                if not should_retry:
                    logger.error(
                        f"[Groq-LLM] Error permanen (model tidak tersedia/decommissioned/terlalu besar), "
                        f"TIDAK retry lagi (hemat request): {e}"
                    )
                    break

                logger.warning(f"[Groq-LLM] Attempt {attempt} gagal karena: {e}. Mengulang dalam {wait} detik...")
                if attempt < GROQ_RETRIES:
                    time.sleep(wait)

        logger.error(f"[Groq-LLM] Gagal memproses data secara permanen.")
        raise RuntimeError("Groq gagal memproses chunk secara permanen")


# ==========================================
# 6c. MULTI-PROVIDER FALLBACK CHAIN
# ==========================================
# Urutan backend yang dicoba per chunk: backend utama dari config.yaml (ai.llm_backend)
# duluan, lalu backend cloud lain yang API key-nya tersedia (jadi kalau Groq kena limit,
# otomatis lari ke Gemini tanpa perlu ganti config manual), dan Ollama lokal SELALU jadi
# fallback paling akhir (kalau server Ollama tidak jalan, ini juga akan gagal & di-skip -
# tidak masalah, tetap aman karena hanya dicoba kalau semua cloud sudah gagal).
BACKEND_LABELS = {"groq": "Groq", "gemini": "Gemini", "ollama": "Ollama (lokal)"}


def _llm_backend_fallback_order() -> List[str]:
    order = [LLM_BACKEND]
    if GROQ_API_KEY and "groq" not in order:
        order.append("groq")
    if GEMINI_API_KEY and "gemini" not in order:
        order.append("gemini")
    if "ollama" not in order:
        order.append("ollama")
    return order


def analyze_chunks_parallel(chunk_processor: SmartChunkProcessor, chunks: List[Dict],
                             profile: dict, num_clips_target: int, duration_instruction: str,
                             progress_cb=None, backend_order: Optional[List[str]] = None) -> List[Dict]:
    """Jalankan analisis semua chunk secara paralel (bounded worker pool). Tiap chunk
    dicoba lewat backend_order berurutan: kalau backend pertama gagal permanen (error,
    bukan cuma 'tidak ada momen menarik'), otomatis lanjut ke backend berikutnya di
    chain - bukan langsung menyerah untuk chunk itu."""
    all_clips: List[Dict] = []
    total = len(chunks)
    completed = 0
    lock = threading.Lock()
    backend_order = backend_order or _llm_backend_fallback_order()

    fn_map = {
        "groq": chunk_processor.analyze_chunk_groq,
        "gemini": chunk_processor.analyze_chunk_gemini,
        "ollama": chunk_processor.analyze_chunk,
    }
    chain = [(name, fn_map[name]) for name in backend_order if name in fn_map]
    logger.info(f"Chain fallback LLM untuk chunk analysis: {' -> '.join(BACKEND_LABELS.get(n, n) for n, _ in chain)}")

    # Jangan pakai profile['clips_per_chunk'] mentah-mentah - itu cuma nilai default.
    # Kalau user minta num_clips lebih banyak dari (jumlah_chunk x clips_per_chunk default),
    # hasil akhirnya PASTI kurang dari yang diminta walau tidak ada satupun yang gagal.
    # Di sini kita minta oversampling (1.6x) per chunk supaya ada buffer untuk kandidat
    # yang nanti kena dedup/filter durasi atau gagal saat rendering, dibatasi supaya
    # tidak minta angka yang tidak realistis dari satu chunk.
    clips_per_chunk = max(
        profile['clips_per_chunk'],
        math.ceil((num_clips_target * 1.6) / max(total, 1))
    )
    clips_per_chunk = min(clips_per_chunk, 8)
    logger.info(f"Target {num_clips_target} klip dari {total} chunk -> minta {clips_per_chunk} klip/chunk")

    def _run(i: int, chunk: Dict) -> List[Dict]:
        last_err = None
        for name, analyze_fn in chain:
            try:
                return analyze_fn(
                    chunk=chunk, chunk_num=i + 1, total_chunks=total,
                    num_clips=clips_per_chunk, prompt_style=profile['prompt_style'],
                    duration_instruction=duration_instruction,
                )
            except Exception as e:
                last_err = e
                logger.warning(
                    f"Chunk {i+1}/{total}: backend {BACKEND_LABELS.get(name, name)} gagal ({e}) - "
                    f"{'coba backend berikutnya...' if (name, analyze_fn) != chain[-1] else 'sudah backend terakhir di chain.'}"
                )
                continue
        logger.error(f"Chunk {i+1}/{total}: SEMUA backend AI gagal. Error terakhir: {last_err}")
        return []

    with ThreadPoolExecutor(max_workers=max(1, MAX_PARALLEL_CHUNKS), thread_name_prefix="chunk") as executor:
        futures = {executor.submit(_run, i, c): i for i, c in enumerate(chunks)}
        for future in as_completed(futures):
            clips = future.result()
            with lock:
                all_clips.extend(clips)
                completed += 1
                if progress_cb:
                    progress_cb(completed, total)

    return all_clips


def select_best_clips(all_clips_data: List[Dict], num_clips: int,
                       min_duration: int = 20, max_duration: int = 180) -> List[Dict]:
    """Sort by score, hapus duplikat overlap, filter durasi, fallback kalau kurang."""
    all_clips_data.sort(key=lambda x: x.get('score', 0), reverse=True)

    unique_clips: List[Dict] = []
    for clip in all_clips_data:
        is_duplicate = False
        for existing in unique_clips:
            overlap_start = max(clip['start_time'], existing['start_time'])
            overlap_end = min(clip['end_time'], existing['end_time'])
            overlap_duration = overlap_end - overlap_start
            clip_duration = clip['end_time'] - clip['start_time']
            if clip_duration > 0 and overlap_duration > 0 and overlap_duration / clip_duration > 0.5:
                is_duplicate = True
                break
        if not is_duplicate:
            unique_clips.append(clip)

    final_clips = unique_clips[:num_clips]
    final_clips = [c for c in final_clips if min_duration <= (c['end_time'] - c['start_time']) <= max_duration]

    if len(final_clips) < num_clips and unique_clips:
        logger.warning(f"Hanya {len(final_clips)} klip valid. Menggunakan fallback...")
        for clip in unique_clips:
            if len(final_clips) >= num_clips:
                break
            if clip in final_clips:
                continue
            duration = clip['end_time'] - clip['start_time']
            if duration < min_duration:
                clip = dict(clip)
                clip['end_time'] = clip['start_time'] + max(min_duration + 10, duration + 10)
            elif duration > max_duration:
                clip = dict(clip)
                clip['end_time'] = clip['start_time'] + max_duration - 1
            final_clips.append(clip)

    return final_clips


# ==========================================
# 8. TRANSCRIPT CACHE
# ==========================================
def _source_cache_key(url_or_file: str) -> str:
    """URL di-hash langsung; file lokal di-hash berdasarkan path+size+mtime (murah, tanpa baca isi file)."""
    if isinstance(url_or_file, str) and url_or_file.startswith("http"):
        raw = url_or_file
    else:
        p = Path(url_or_file)
        try:
            stat = p.stat()
            raw = f"{p.name}-{stat.st_size}-{stat.st_mtime}"
        except FileNotFoundError:
            raw = str(url_or_file)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]


def load_cached_transcript(cache_key: str) -> Optional[str]:
    if not CACHE_TRANSCRIPTS:
        return None
    cache_file = CACHE_DIR / f"{cache_key}.txt"
    if cache_file.exists():
        logger.info(f"Transcript cache HIT ({cache_key})")
        return cache_file.read_text(encoding='utf-8')
    return None


def save_cached_transcript(cache_key: str, transcript: str) -> None:
    if not CACHE_TRANSCRIPTS:
        return
    (CACHE_DIR / f"{cache_key}.txt").write_text(transcript, encoding='utf-8')


# ==========================================
# 9. CLEANUP (background, jaga disk tidak numpuk)
# ==========================================
def cleanup_old_jobs() -> None:
    cutoff = time.time() - CACHE_MAX_AGE_HOURS * 3600
    for job_dir in JOBS_DIR.iterdir():
        if not job_dir.is_dir():
            continue
        try:
            if job_dir.stat().st_mtime < cutoff:
                shutil.rmtree(job_dir, ignore_errors=True)
                logger.info(f"Cleanup: hapus job lama {job_dir.name}")
        except Exception as e:
            logger.warning(f"Cleanup gagal untuk {job_dir}: {e}")


def _cleanup_loop() -> None:
    while True:
        time.sleep(3600)  # tiap 1 jam
        cleanup_old_jobs()


threading.Thread(target=_cleanup_loop, daemon=True, name="cleanup").start()


# ==========================================
# 10. MAIN PROCESSING PIPELINE
# ==========================================
def process_clip_pipeline(url_or_file: str, duration_mode: str, content_type: str,
                           progress=gr.Progress()) -> Tuple[str, List[Dict]]:
    """Main pipeline dengan Content-Aware Processing + per-job isolation.

    Return: (status_message, list of dict per klip berhasil)
    Tiap dict: {path, title, score, reason, caption}
    """

    if not url_or_file:
        return "❌ Masukkan YouTube URL atau upload video file.", []

    min_dur, max_dur = DURATION_PRESETS.get(duration_mode, DURATION_PRESETS[DEFAULT_DURATION_PRESET]) or (20, 180)
    is_auto_duration = DURATION_PRESETS.get(duration_mode) is None
    duration_instruction = (
        "Durasi tiap klip TIDAK harus seragam - pilih durasi paling pas untuk tiap momen "
        "(idealnya antara 20-180 detik), sesuai kebutuhan cerita/insight-nya masing-masing."
        if is_auto_duration else
        f"Durasi tiap klip WAJIB antara {min_dur}-{max_dur} detik."
    )

    acquired = _job_semaphore.acquire(timeout=1)
    if not acquired:
        return f"⏳ Server sedang memproses {MAX_CONCURRENT_JOBS} job lain. Coba lagi sebentar.", []

    job_id = uuid.uuid4().hex[:8]
    job_name = f"{time.strftime('%Y%m%d_%H%M')}_{content_type}_{job_id}"
    job_dir = JOBS_DIR / job_name
    job_dir.mkdir(parents=True, exist_ok=True)
    logger.info(f"=== JOB {job_id} START (content_type={content_type}, duration_mode={duration_mode}) ===")

    try:
        profile = CONTENT_PROFILES.get(content_type, CONTENT_PROFILES["Lainnya"])

        # --- STAGE 1: DOWNLOAD / RESOLVE SOURCE ---
        progress(0.05, desc="📥 Menyiapkan video sumber...")
        source_file = None
        cache_key = None

        if isinstance(url_or_file, str) and url_or_file.startswith("http"):
            # Suffix backend ke cache key: selama masa verifikasi Groq vs Whisper, ini
            # mencegah hasil transkrip satu backend "menutupi" hasil backend lain di cache
            # untuk source yang sama.
            cache_key = f"{_source_cache_key(url_or_file)}_{STT_BACKEND}"
            source_file = str(job_dir / "source.mp4")
            ydl_opts = {
                'format': 'bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b',
                'merge_output_format': 'mp4',
                'outtmpl': source_file,
                'quiet': True,
                'no_warnings': True,
                'no_playlist': True,
                'concurrent_fragment_downloads': 4,  # download lebih cepat
            }
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([url_or_file])
                logger.info(f"[{job_id}] Video downloaded: {source_file}")
            except Exception as e:
                return f"❌ Gagal download video: {str(e)}", []
        else:
            src_path = url_or_file.name if hasattr(url_or_file, 'name') else str(url_or_file)
            cache_key = f"{_source_cache_key(src_path)}_{STT_BACKEND}"
            source_file = src_path

        if not source_file or not os.path.exists(source_file):
            return "❌ File sumber tidak ditemukan!", []

        # --- Validasi durasi sebelum proses berat ---
        duration = get_video_duration_seconds(source_file)
        if duration is not None and duration > MAX_VIDEO_MINUTES * 60:
            return (f"❌ Video terlalu panjang ({duration/60:.1f} menit). "
                    f"Batas maksimal {MAX_VIDEO_MINUTES} menit."), []

        # Jumlah klip dihitung otomatis dari panjang video sumber (bukan input manual lagi)
        num_clips = estimate_num_clips(duration, min_dur, max_dur)
        logger.info(f"[{job_id}] Video {duration}s -> target {num_clips} klip (durasi_mode={duration_mode})")

        # --- STAGE 2: TRANSCRIPTION (dengan cache + VAD filter) ---
        progress(0.15, desc="🎙️ Transkripsi audio...")

        segment_transcript = load_cached_transcript(cache_key) if cache_key else None

        if segment_transcript is None:
            if STT_BACKEND == "groq":
                progress(0.17, desc="🎧 Mengekstrak audio untuk Groq API...")
                audio_path = str(job_dir / "audio_extract.mp3")
                if not extract_audio_for_stt(source_file, audio_path):
                    return "❌ Gagal mengekstrak audio dari video sumber.", []

                progress(0.19, desc="☁️ Transkripsi via Groq Whisper API...")
                try:
                    segment_transcript = transcribe_with_groq(audio_path, job_id)
                finally:
                    if os.path.exists(audio_path):
                        os.remove(audio_path)  # audio mentah tidak perlu disimpan, hemat disk

                if segment_transcript is None:
                    return ("❌ Transkripsi (Groq) gagal setelah beberapa kali percobaan. "
                            "Cek log untuk detail error."), []

            else:  # STT_BACKEND == "whisper" (lokal/GPU - dipertahankan untuk rollback & perbandingan)
                try:
                    with _whisper_lock:  # cegah 2 job pakai GPU whisper bersamaan
                        segments, info = whisper_model.transcribe(
                            source_file,
                            beam_size=5,
                            word_timestamps=True,
                            vad_filter=VAD_FILTER,  # skip silence -> lebih cepat & transkrip lebih bersih
                        )
                        segment_transcript = ""
                        for seg in segments:
                            segment_transcript += f"[{seg.start:.2f}s - {seg.end:.2f}s] {seg.text.strip()}\n"
                except Exception as e:
                    return f"❌ Transkripsi gagal: {str(e)}", []

            logger.info(f"[{job_id}] Transkripsi selesai ({STT_BACKEND}): {len(segment_transcript)} karakter")
            if cache_key:
                save_cached_transcript(cache_key, segment_transcript)

        else:
            progress(0.24, desc="⚡ Memakai transkrip dari cache...")

        (job_dir / "full_transcript.txt").write_text(segment_transcript, encoding='utf-8')
        progress(0.25, desc=f"🧠 AI menganalisis ({content_type} mode)...")

        # --- STAGE 3: AI ANALYSIS (single-call cloud kalau muat, chunked + fallback chain kalau tidak) ---
        backend_order = _llm_backend_fallback_order()
        logger.info(f"[{job_id}] Chain fallback LLM: {' -> '.join(BACKEND_LABELS.get(b, b) for b in backend_order)}")

        chunk_processor = SmartChunkProcessor(
            max_chars_per_chunk=profile['chunk_size'],
            overlap_chars=profile['overlap']
        )

        all_clips_data: Optional[List[Dict]] = None
        primary_backend = backend_order[0]

        if primary_backend in ("gemini", "groq"):
            backend_label = BACKEND_LABELS[primary_backend]
            single_call_fn = (
                chunk_processor.analyze_chunk_gemini if primary_backend == "gemini"
                else chunk_processor.analyze_chunk_groq
            )
            # PENTING: threshold single-call BEDA per backend - TPM Groq (default 12.000
            # token/menit) jauh lebih kecil dari budget Gemini. Jangan disamakan, itu yang
            # bikin transkrip panjang ditembak 1x panggilan dan pasti kena 413 "too large".
            single_call_threshold = (
                GEMINI_MAX_CHARS_SINGLE_CALL if primary_backend == "gemini" else GROQ_MAX_CHARS_SINGLE_CALL
            )

            if len(segment_transcript) <= single_call_threshold:
                # Jalur utama: TIDAK ADA chunking sama sekali - transkrip penuh dikirim
                # dalam 1x panggilan ke LLM cloud utama. Kalau backend ini gagal (limit,
                # network, dll), JANGAN menyerah - turun ke jalur chunked di bawah, yang
                # akan mencoba backend lain di chain per chunk.
                logger.info(f"[{job_id}] Transkrip {len(segment_transcript)} karakter -> "
                            f"1x panggilan {backend_label} (full transcript, tanpa chunking)")
                progress(0.35, desc=f"🧠 {backend_label} menganalisis transkrip penuh...")

                # Oversampling ringan (1.3x) supaya ada buffer kandidat untuk dedup/filter
                # durasi di select_best_clips - konsep sama dengan oversampling per-chunk
                # di jalur chunked, hanya faktornya lebih kecil karena ini satu panggilan
                # yang melihat SELURUH transkrip sekaligus (bukan potongan kecil).
                single_call_clips = min(math.ceil(num_clips * 1.3), 20)

                try:
                    all_clips_data = single_call_fn(
                        chunk={"text": segment_transcript, "start_time": 0.0},
                        chunk_num=1, total_chunks=1,
                        num_clips=single_call_clips,
                        prompt_style=profile['prompt_style'],
                        duration_instruction=duration_instruction,
                    )
                    progress(0.65, desc=f"✅ Analisis {backend_label} selesai")
                except Exception as e:
                    logger.warning(f"[{job_id}] Single-call {backend_label} gagal ({e}) -> "
                                    f"turun ke jalur chunked dengan fallback backend lain")
                    all_clips_data = None

        if all_clips_data is None:
            # Jalur chunked: dipakai kalau (a) transkrip terlalu panjang untuk single-call
            # backend utama, (b) backend utama adalah ollama (selalu chunked dari awal), atau
            # (c) single-call backend utama gagal di atas. Tiap chunk dicoba lewat SEMUA
            # backend di chain secara berurutan (lihat analyze_chunks_parallel).
            logger.info(f"[{job_id}] Memakai jalur chunked (chain: "
                        f"{' -> '.join(BACKEND_LABELS.get(b, b) for b in backend_order)})")

            # Ukuran chunk dibatasi ke threshold single-call TERKECIL di antara backend
            # cloud yang ada di chain (saat ini cuma Groq yang punya TPM ketat) - supaya
            # 1 chunk tetap aman ditembak ke backend manapun yang kebagian giliran, bukan
            # cuma aman untuk backend utama saja.
            capped_chunk_size = profile['chunk_size']
            if "groq" in backend_order:
                capped_chunk_size = min(capped_chunk_size, GROQ_MAX_CHARS_SINGLE_CALL)
            if capped_chunk_size < profile['chunk_size']:
                chunk_processor = SmartChunkProcessor(
                    max_chars_per_chunk=capped_chunk_size,
                    overlap_chars=min(profile['overlap'], capped_chunk_size // 4)
                )
                logger.info(f"[{job_id}] Ukuran chunk dibatasi ke {capped_chunk_size} karakter "
                            f"(profil aslinya {profile['chunk_size']}) supaya aman untuk semua backend di chain")

            chunks = chunk_processor.split_transcript(segment_transcript)
            logger.info(f"[{job_id}] Transkrip dibagi jadi {len(chunks)} chunks "
                        f"(paralel {MAX_PARALLEL_CHUNKS} sekaligus)")

            def _chunk_progress(done: int, total: int) -> None:
                progress(0.25 + 0.40 * (done / max(total, 1)),
                          desc=f"Menganalisis chunk {done}/{total}...")

            all_clips_data = analyze_chunks_parallel(
                chunk_processor, chunks, profile, num_clips, duration_instruction,
                _chunk_progress, backend_order=backend_order,
            )

        gc.collect()

        # --- STAGE 4: MERGE & SELECT BEST CLIPS ---
        logger.info(f"[{job_id}] Total momen ditemukan: {len(all_clips_data)}")
        final_clips = select_best_clips(all_clips_data, num_clips, min_duration=min_dur, max_duration=max_dur)

        # Jaga-jaga: pastikan start/end time tidak melebihi durasi video sumber (bisa
        # kejadian di jalur fallback saat momen mepet ujung video). Klip hasil clamp
        # yang jadi terlalu pendek (<5s) dibuang - file begini rawan bikin ffmpeg/OpenCV
        # gagal baca metadata (fps tidak valid) di tahap cutting/tracking.
        if duration is not None:
            clamped_clips = []
            for clip in final_clips:
                clip = dict(clip)
                clip['start_time'] = max(0.0, min(clip['start_time'], duration))
                clip['end_time'] = max(0.0, min(clip['end_time'], duration))
                if clip['end_time'] - clip['start_time'] >= 5:
                    clamped_clips.append(clip)
                else:
                    logger.warning(f"[{job_id}] Klip dibuang: mepet ujung video sumber setelah clamp "
                                    f"({clip['start_time']:.1f}s-{clip['end_time']:.1f}s)")
            final_clips = clamped_clips

        if not final_clips:
            return "⚠️ Tidak ada momen FYP yang valid ditemukan.", []

        logger.info(f"[{job_id}] {len(final_clips)} klip terbaik dipilih untuk rendering")

        # --- STAGE 5a: PARALLEL CUTTING (stream copy = cepat, seek dari -i) ---
        progress(0.65, desc="✂️ Memotong klip (paralel)...")
        encoder = get_video_encoder()
        raw_paths: Dict[int, str] = {}

        def _cut_clip(i: int, clip: Dict) -> Tuple[int, Optional[str]]:
            start, end = clip["start_time"], clip["end_time"]
            raw_path = str(job_dir / f"raw_clip_{i}.mp4")
            last_err_text = ""
            for attempt in range(1, 3):  # coba max 2x - encoder hardware (NVENC) sering gagal transient
                try:
                    subprocess.run([
                        "ffmpeg", "-y",
                        "-ss", str(start),
                        "-i", source_file,
                        "-to", str(end - start),
                        "-c:v", encoder, "-preset", "fast" if encoder == "libx264" else "p4",
                        "-c:a", "aac",
                        raw_path
                    ], capture_output=True, check=True, timeout=300)
                    return i, raw_path
                except subprocess.CalledProcessError as e:
                    last_err_text = e.stderr.decode(errors='ignore')[-500:] if e.stderr else str(e)
                    logger.warning(f"[{job_id}] Cutting clip {i+1} attempt {attempt}/2 gagal: {last_err_text}")
                    time.sleep(1.5)
                except Exception as e:
                    last_err_text = str(e)
                    logger.warning(f"[{job_id}] Cutting clip {i+1} attempt {attempt}/2 gagal: {e}")
                    time.sleep(1.5)
            logger.error(f"[{job_id}] Cutting clip {i+1} gagal permanen: {last_err_text}")
            return i, None

        with ThreadPoolExecutor(max_workers=max(1, CUT_WORKERS), thread_name_prefix="cut") as executor:
            futures = [executor.submit(_cut_clip, i, c) for i, c in enumerate(final_clips)]
            for future in as_completed(futures):
                i, raw_path = future.result()
                if raw_path:
                    raw_paths[i] = raw_path

        cutting_failed_count = len(final_clips) - len(raw_paths)

        # --- STAGE 5b: FACE TRACKING (sequential - lebih aman untuk shared GPU model) ---
        progress(0.80, desc="🎬 Face tracking & crop...")
        final_results: List[Dict] = []
        tracking_failed_count = 0
        try:
            from active_speaker import track_and_crop
        except ImportError as e:
            logger.error(f"[{job_id}] Modul active_speaker tidak ditemukan: {e}")
            return f"❌ Modul face-tracking tidak tersedia: {str(e)}", []

        for i, clip in enumerate(final_clips):
            if i not in raw_paths:
                continue  # cutting gagal untuk clip ini, skip (bukan abort semua)

            raw_clip_path = raw_paths[i]
            score = clip.get('score', 0)
            final_clip_path = str(job_dir / f"clip_{i+1:02d}_score{score}.mp4")
            progress(0.80 + 0.19 * (i / max(len(final_clips), 1)),
                      desc=f"Tracking clip {i+1}/{len(final_clips)}...")

            try:
                success = False
                for t_attempt in range(1, 3):  # retry 1x - GPU (NVENC/YOLO) kadang gagal transient
                    success = track_and_crop(
                        raw_clip_path, final_clip_path,
                        face_interval=profile['face_interval'],
                        smoothing=profile['smoothing'],
                    )
                    if success and os.path.exists(final_clip_path):
                        break
                    logger.warning(f"[{job_id}] Clip {i+1} tracking attempt {t_attempt}/2 gagal, {'retry...' if t_attempt < 2 else 'menyerah.'}")
                    time.sleep(1.5)

                if success and os.path.exists(final_clip_path):
                    final_results.append({
                        "path": final_clip_path,
                        "title": clip.get("title", f"Klip {i+1}"),
                        "score": score,
                        "reason": clip.get("reason", ""),
                        "caption": clip.get("caption", ""),
                    })
                    logger.info(f"[{job_id}] Clip {i+1} selesai: {Path(final_clip_path).name}")
                else:
                    tracking_failed_count += 1
                    logger.warning(f"[{job_id}] Clip {i+1} tracking gagal permanen setelah 2x percobaan")
            except Exception as e:
                tracking_failed_count += 1
                logger.warning(f"[{job_id}] Clip {i+1} error saat tracking: {e} (lanjut clip berikutnya)")
            finally:
                if os.path.exists(raw_clip_path):
                    os.remove(raw_clip_path)

        progress(1.0, desc="✅ Selesai!")

        if not final_results:
            return (f"⚠️ Semua {len(final_clips)} klip gagal di-render "
                    f"({cutting_failed_count} gagal cutting, {tracking_failed_count} gagal tracking). "
                    f"Cek terminal/log untuk pesan error detail."), []

        success_msg = (f"✅ Berhasil membuat {len(final_results)} klip viral ({content_type} mode)")
        if len(final_results) < num_clips:
            reasons = []
            if len(all_clips_data) < num_clips:
                reasons.append(f"AI cuma menemukan {len(all_clips_data)} kandidat momen dari transkrip")
            if len(final_clips) < len(all_clips_data):
                reasons.append(f"{len(all_clips_data) - len(final_clips)} kandidat dibuang (durasi/duplikat)")
            if cutting_failed_count:
                reasons.append(f"{cutting_failed_count} gagal saat cutting")
            if tracking_failed_count:
                reasons.append(f"{tracking_failed_count} gagal saat face-tracking")
            reason_text = "; ".join(reasons) if reasons else "alasan tidak diketahui, cek log"
            success_msg += f" dari {num_clips} yang diminta ({reason_text})"
        success_msg += f" - Job ID: {job_id}"
        logger.info(f"[{job_id}] {success_msg}")
        return success_msg, final_results

    except Exception as e:
        logger.exception(f"[{job_id}] Pipeline error tak terduga")
        return f"❌ Terjadi error: {str(e)}", []

    finally:
        # Bersihkan source video yang didownload (hemat disk), simpan hasil clip saja
        try:
            if isinstance(url_or_file, str) and url_or_file.startswith("http"):
                src = job_dir / "source.mp4"
                if src.exists():
                    src.unlink()
        except Exception:
            pass
        _job_semaphore.release()
        logger.info(f"=== JOB {job_id} END ===")


# ==========================================
# 11. PROFESSIONAL UI (Multipage: /  dan  /hasil-klip)
# ==========================================
custom_css = """
.gradio-container {
    max-width: 1400px !important;
    margin: 0 auto;
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
}
.header-banner {
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    padding: 40px;
    border-radius: 16px;
    text-align: center;
    margin-bottom: 30px;
    box-shadow: 0 10px 40px rgba(102, 126, 234, 0.3);
}
.header-banner h1 {
    color: white;
    font-size: 2.5em;
    margin: 0 0 10px 0;
    font-weight: 700;
}
.header-banner p {
    color: rgba(255, 255, 255, 0.9);
    font-size: 1.1em;
    margin: 0;
}
.clip-card {
    border: 1px solid rgba(120, 120, 140, 0.25);
    border-radius: 14px;
    padding: 16px;
    margin-bottom: 16px;
    background: rgba(120, 120, 140, 0.04);
}
"""

MAX_CLIPS = 10  # jumlah slot UI statis, juga batas atas MAX_CLIPS_AUTO di atas


def _build_clip_card_updates(results: List[Dict]) -> List:
    """Bangun list gr.update() untuk mengisi slot clip-card statis, dipakai baik oleh
    halaman Generate (tidak lagi dipakai langsung) maupun halaman Hasil Klip."""
    updates: List = []
    for i in range(MAX_CLIPS):
        if i < len(results):
            r = results[i]
            score = r.get('score', 0)
            title = r.get('title') or f"Klip {i + 1}"
            reason = r.get('reason', '')
            caption_text = r.get('caption', '')
            title_html = (
                f"### #{i + 1}. {title}\n\n"
                f'<span style="display:inline-block;background:linear-gradient(135deg,#667eea,#764ba2);'
                f'color:white;padding:4px 14px;border-radius:20px;font-weight:700;font-size:0.85em;">'
                f'🔥 {score}/100 Virality</span>\n\n'
                f"**Alasan viral:** {reason}"
            )
            updates.append(gr.update(visible=True))        # row
            updates.append(gr.update(value=r['path']))     # video
            updates.append(gr.update(value=title_html))    # title markdown
            updates.append(gr.update(value=caption_text))  # caption textbox
            updates.append(gr.update(value=r['path']))     # download button
            updates.append(gr.update(value="📋 Salin Caption"))  # copy button (reset label)
        else:
            updates.append(gr.update(visible=False))       # row
            updates.append(gr.update())                    # video: biarkan (row disembunyikan)
            updates.append(gr.update(value=""))             # title markdown
            updates.append(gr.update(value=""))             # caption textbox
            updates.append(gr.update())                    # download button: biarkan
            updates.append(gr.update(value="📋 Salin Caption"))  # copy button
    return updates


def _revert_copy_label():
    """Kembalikan label tombol salin ke semula setelah sebentar, sebagai feedback visual saja."""
    time.sleep(1.5)
    return gr.update(value="📋 Salin Caption")


with gr.Blocks(title="ClipSAI Pro - Content-Aware Clipper") as app:

    # Disimpan di localStorage browser (bukan cuma sesi) supaya bertahan saat pindah
    # dari halaman Generate ke halaman Hasil Klip (URL/halaman terpisah -> full page load).
    results_state = gr.BrowserState([], storage_key="clipsai_last_results")

    # ------------------------------------------------------------------
    # HALAMAN 1: GENERATE (input + status proses, tetap di halaman ini)
    # ------------------------------------------------------------------
    gr.HTML("""
    <div class="header-banner">
        <h1>🎬 ClipSAI Pro</h1>
        <p>AI-Powered Viral Clipper dengan Content-Aware Processing (Optimized)</p>
    </div>
    """)

    with gr.Row():
        with gr.Column(scale=1):
            gr.Markdown("### 📥 1. Input Source")

            input_source = gr.Textbox(
                label="YouTube URL",
                placeholder="https://www.youtube.com/watch?v=...",
                lines=1
            )

            input_file = gr.File(
                label="Or Upload Video File",
                file_types=["video"],
                type="filepath"
            )

            gr.Markdown("### 2. Content Type (PENTING!)")

            content_type = gr.Radio(
                choices=["Dakwah", "Podcast", "Lainnya"],
                value="Lainnya",
                label="Pilih Jenis Konten",
                info="Sistem akan menyesuaikan AI prompt dan face-tracking untuk jenis konten ini"
            )

            gr.Markdown("### ⚙️ 3. Durasi Klip")

            duration_mode = gr.Radio(
                choices=list(DURATION_PRESETS.keys()),
                value=DEFAULT_DURATION_PRESET,
                label="Target Durasi Klip",
                info="Jumlah klip dihitung otomatis dari panjang video sumber"
            )

            with gr.Accordion("Advanced Settings", open=False):
                gr.Markdown(f"""
                **Current Configuration:**
                - AI Model: {'☁️ Gemini (' + GEMINI_MODEL + ')' if LLM_BACKEND == 'gemini' else ('☁️ Groq (' + GROQ_LLM_MODEL + ')' if LLM_BACKEND == 'groq' else '🖥️ Ollama (' + DEFAULT_OLLAMA_MODEL + ')')}
                - STT Backend: {'☁️ Groq (' + GROQ_MODEL + ')' if STT_BACKEND == 'groq' else '🖥️ Whisper lokal (' + WHISPER_MODEL_SIZE + ', VAD: ' + ('ON' if VAD_FILTER else 'OFF') + ')'}
                - Video Encoder: auto-detect (NVENC jika tersedia, fallback libx264)
                - Parallel chunk analysis: {MAX_PARALLEL_CHUNKS} sekaligus
                - Parallel clip cutting: {CUT_WORKERS} sekaligus
                - Max job bersamaan: {MAX_CONCURRENT_JOBS}
                - Max durasi video: {MAX_VIDEO_MINUTES} menit
                - Jumlah klip: otomatis ({MIN_CLIPS_AUTO}-{MAX_CLIPS_AUTO}, tergantung panjang video)
                - Output: 1080x1920 (9:16 Vertical)
                - Tracking: YOLOv8-Face multi-wajah + Active Speaker (motion mulut) + Smart Lock

                **Content Profiles:**
                - Dakwah: Chunk 12K chars, interval 25 frames
                - Podcast: Chunk 8K chars, interval 10 frames
                - Lainnya: Chunk 10K chars, interval 15 frames
                """)

            run_btn = gr.Button("🚀 Generate Viral Clips", variant="primary", size="lg")

        with gr.Column(scale=1):
            gr.Markdown("### 4. Processing Status")

            status_text = gr.Textbox(
                label="Status", interactive=False,
                placeholder="Waiting for input...", lines=6
            )

            goto_results_html = gr.HTML(visible=False)

            gr.Markdown("""
            ### 💡 Tips Content-Aware:
            - **Dakwah**: Fokus momen menyentuh hati, storytelling
            - **Podcast**: Insight, cerita, tips praktis, chemistry, debat kalau ada
            - **Lainnya**: Balanced untuk semua jenis konten

            Hasil klip akan muncul di halaman terpisah **"Hasil Klip"**
            (lihat menu navigasi di bagian atas) setelah proses selesai.
            """)

    def run_pipeline_wrapper(url, file, content, duration_mode_choice):
        source = url if url else file
        status_msg, results = process_clip_pipeline(source, duration_mode_choice, content)

        if results:
            # PENTING: BUKAN <a href> biasa. Href langsung memicu full page reload SEKETIKA
            # klik terjadi, padahal penulisan results_state (gr.BrowserState) ke localStorage
            # browser oleh Gradio adalah proses ASYNC yang jalan setelah return value ini
            # diterima frontend - kalau reload duluan sebelum localStorage sempat ditulis,
            # halaman /hasil-klip akan load dalam keadaan kosong ("Belum ada klip") meskipun
            # klip sebenarnya berhasil di-generate. Delay kecil di sini memberi waktu tulisan
            # localStorage selesai dulu sebelum browser benar-benar pindah halaman.
            link_html = (
                '<a href="/hasil-klip" target="_self" '
                'onclick="event.preventDefault(); '
                'setTimeout(() => { window.location.href=\'/hasil-klip\'; }, 300); return false;" '
                'style="display:inline-block;margin-top:8px;padding:10px 18px;'
                'background:linear-gradient(135deg,#667eea,#764ba2);color:white;'
                'border-radius:10px;text-decoration:none;font-weight:600;">'
                '🎬 Buka Halaman Hasil Klip →</a>'
            )
            link_update = gr.update(value=link_html, visible=True)
        else:
            link_update = gr.update(value="", visible=False)

        return status_msg, results, link_update

    run_btn.click(
        fn=run_pipeline_wrapper,
        inputs=[input_source, input_file, content_type, duration_mode],
        outputs=[status_text, results_state, goto_results_html]
    )

# ------------------------------------------------------------------
# HALAMAN 2: HASIL KLIP (URL/halaman terpisah: /hasil-klip)
# ------------------------------------------------------------------
with app.route("Hasil Klip", "/hasil-klip") as results_page:

    gr.HTML("""
    <div class="header-banner">
        <h1>🎬 Hasil Klip</h1>
        <p>Klip viral hasil generate terakhir kamu</p>
    </div>
    """)

    empty_state_md = gr.Markdown(
        "Belum ada klip. Silakan generate dulu di halaman **Home**.",
        visible=True
    )

    clip_rows: List[gr.Row] = []
    clip_videos: List[gr.Video] = []
    clip_titles: List[gr.Markdown] = []
    clip_captions: List[gr.Textbox] = []
    clip_downloads: List[gr.DownloadButton] = []
    clip_copy_btns: List[gr.Button] = []

    for _i in range(MAX_CLIPS):
        with gr.Row(visible=False, elem_classes="clip-card") as _row:
            with gr.Column(scale=2, min_width=220):
                _video = gr.Video(show_label=False, height=420)
            with gr.Column(scale=3):
                _title_md = gr.Markdown()
                _caption = gr.Textbox(
                    label="📱 Caption Medsos (siap pakai, bisa diedit sebelum posting)",
                    lines=4
                )
                with gr.Row():
                    _copy_btn = gr.Button("📋 Salin Caption", size="sm")
                    _download = gr.DownloadButton("⬇️ Download Clip", size="sm")
                _copy_btn.click(
                    fn=None,
                    inputs=[_caption],
                    outputs=[_copy_btn],
                    js="(caption) => { navigator.clipboard.writeText(caption || ''); return ['✅ Tersalin!']; }"
                ).then(fn=_revert_copy_label, outputs=[_copy_btn])
        clip_rows.append(_row)
        clip_videos.append(_video)
        clip_titles.append(_title_md)
        clip_captions.append(_caption)
        clip_downloads.append(_download)
        clip_copy_btns.append(_copy_btn)

    clip_outputs = [empty_state_md]
    for i in range(MAX_CLIPS):
        clip_outputs += [clip_rows[i], clip_videos[i], clip_titles[i], clip_captions[i], clip_downloads[i], clip_copy_btns[i]]

    def load_results_page(results: List[Dict]):
        updates = [gr.update(visible=not results)]  # empty_state_md
        updates += _build_clip_card_updates(results or [])
        return updates

    results_page.load(
        fn=load_results_page,
        inputs=[results_state],
        outputs=clip_outputs
    )

# ==========================================
# 12. APPLICATION LAUNCH
# ==========================================
if __name__ == "__main__":
    launch_kwargs = dict(
        server_name=config['app']['server_host'],
        server_port=config['app']['server_port'],
        theme=gr.themes.Soft(primary_hue="indigo"),
        show_error=True,
        css=custom_css,
        # PENTING: tanpa ini, Gradio MENOLAK serve file dari luar folder kerja default-nya -
        # ini penyebab utama "preview klip tidak muncul": video/thumbnail path valid di
        # disk, tapi browser dapat 403 saat gr.Video/<img> coba memuatnya via /file=...
        allowed_paths=[str(OUTPUT_DIR.resolve())],
    )
    if AUTH_USERNAME and AUTH_PASSWORD:
        launch_kwargs["auth"] = (AUTH_USERNAME, AUTH_PASSWORD)
        logger.info("Auth diaktifkan untuk akses Gradio.")

    # queue() penting: membatasi berapa request yang diproses bersamaan di level Gradio,
    # selaras dengan _job_semaphore di level pipeline.
    app.queue(default_concurrency_limit=MAX_CONCURRENT_JOBS).launch(**launch_kwargs)
