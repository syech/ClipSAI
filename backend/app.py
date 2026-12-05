"""
ClipSAI Pro - AI Viral Video Clipper (Refactored)
Content-Aware Processing untuk Dakwah, Podcast, dan Lainnya.

Backend AI:
- STT: YouTube subtitle (gratis) → Groq Whisper (cloud) → Whisper lokal (GPU)
- LLM: Groq (cloud) → Ollama (lokal)

UI:
- Utama: Next.js (frontend/) melalui FastAPI (backend/api.py).
- Gradio di bawah `if __name__ == "__main__"` = LEGACY, hanya cadangan/
  pengembangan, tidak dipakai UI utama.

Fitur utama:
- Multi-backend dengan automatic fallback chain
- Parallel chunk analysis + parallel ffmpeg cutting
- Job isolation (UUID), transcript caching, background cleanup
- Multi-face tracking + active speaker detection
- Multiple aspect ratios (9:16, 16:9, 1:1, 4:5)
- File-based results state (reliable cross-page)
"""

import gradio as gr
import os
import json
import subprocess
import yaml
import logging
import logging.handlers
import hashlib
import shutil
import threading
import time
import uuid
import gc
import math
import re
from pathlib import Path
from typing import List, Tuple, Dict, Optional, Callable
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor, as_completed
from dotenv import load_dotenv

# Root project = satu level di atas folder backend/ (tempat config.yaml, .env, output_clips/).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load .env file otomatis (API keys tidak perlu diset manual tiap kali)
load_dotenv(PROJECT_ROOT / ".env")


def _register_nvidia_dll_dirs() -> None:
    """Daftarkan folder DLL CUDA dari paket pip `nvidia-*` ke search path Windows.

    ctranslate2 memuat cublas64_12.dll secara dinamis saat inferensi GPU. Di
    Windows, DLL itu ada di site-packages/nvidia/*/bin tetapi TIDAK otomatis
    dicari, sehingga muncul "Library cublas64_12.dll is not found" walaupun
    paketnya terpasang. Menambahkannya di sini memperbaiki jalur CUDA Whisper.
    Aman di Linux/macOS dan bila paket nvidia tidak ada (no-op).
    """
    if os.name != "nt" or not hasattr(os, "add_dll_directory"):
        return
    import site
    import glob

    roots = set(site.getsitepackages() or [])
    try:
        roots.add(site.getusersitepackages())
    except Exception:
        pass
    dll_dirs = [
        d for root in roots
        for d in glob.glob(os.path.join(root, "nvidia", "*", "bin"))
        if os.path.isdir(d)
    ]
    # ctranslate2 memuat cublas lewat LoadLibrary biasa (bukan LoadLibraryEx),
    # yang mengabaikan os.add_dll_directory → PATH tetap wajib ikut diisi.
    if dll_dirs:
        os.environ["PATH"] = os.pathsep.join(dll_dirs + [os.environ.get("PATH", "")])
    for dll_dir in dll_dirs:
        try:
            os.add_dll_directory(dll_dir)
        except OSError:
            pass


_register_nvidia_dll_dirs()

try:
    import torch  # noqa: F401 - load cuDNN torch sebelum ctranslate2
except ImportError:
    pass

from faster_whisper import WhisperModel
import ollama
from pydantic import BaseModel, Field
import yt_dlp

# Audio processing imports
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

# ==========================================
# 1. LOGGING
# ==========================================
LOG_PATH = PROJECT_ROOT / "clipsai.log"
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - [%(threadName)s] - %(message)s',
    handlers=[
        # Rotasi: cegah clipsai.log tumbuh tanpa batas (dulu bisa ratusan MB).
        logging.handlers.RotatingFileHandler(
            LOG_PATH, maxBytes=10 * 1024 * 1024, backupCount=3, encoding='utf-8'
        ),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ==========================================
# 2. CONFIGURATION
# ==========================================
CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def load_config(path: Path) -> dict:
    """Load config.yaml dengan validasi key wajib + defaults."""
    if not path.exists():
        raise FileNotFoundError(f"config.yaml tidak ditemukan di {path}")

    with open(path, 'r', encoding='utf-8') as f:
        cfg = yaml.safe_load(f) or {}

    for section in ("ai", "app"):
        if section not in cfg:
            raise KeyError(f"config.yaml kekurangan section: '{section}'")

    # Defaults
    ai = cfg["ai"]
    ai.setdefault("stt_backend", "groq")
    ai.setdefault("try_youtube_subs_first", True)
    ai.setdefault("groq_model", "whisper-large-v3")
    ai.setdefault("groq_language", "id")
    ai.setdefault("groq_timeout_seconds", 60)
    ai.setdefault("groq_retries", 3)
    # Batas durasi audio maksimum yang dikirim ke Groq (detik)
    # Jika audio lebih panjang, otomatis pindah ke Whisper lokal
    ai.setdefault("groq_max_audio_duration_sec", 300)  # default 5 menit
    ai.setdefault("whisper_model", "medium")
    ai.setdefault("whisper_model_cpu", "small")  # model lebih kecil saat fallback CPU (lebih cepat di perangkat lemah)
    ai.setdefault("whisper_device", "cuda")
    ai.setdefault("whisper_compute_type", "float16")
    ai.setdefault("vad_filter", True)
    ai.setdefault("audio_extract_bitrate_kbps", 64)
    ai.setdefault("llm_backend", "groq")
    ai.setdefault("temperature", 0.3)
    ai.setdefault("groq_llm_model", "llama-3.3-70b-versatile")
    ai.setdefault("groq_max_chars_single_call", 5000)
    ai.setdefault("groq_tpm_limit", 12000)
    ai.setdefault("groq_tpm_safety_margin", 0.75)
    ai.setdefault("groq_rate_limit_max_wait_seconds", 8)
    ai.setdefault("ollama_model", "qwen2.5:14b")
    ai.setdefault("ollama_retries", 3)
    ai.setdefault("ollama_retry_base_seconds", 2)
    ai.setdefault("max_parallel_chunks", 2)

    app = cfg["app"]
    app.setdefault("server_host", "127.0.0.1")
    app.setdefault("server_port", 7860)
    app.setdefault("output_dir", "output_clips")
    app.setdefault("max_video_minutes", 180)
    app.setdefault("max_concurrent_jobs", 3)
    app.setdefault("cut_workers", 3)
    app.setdefault("cache_transcripts", True)
    app.setdefault("cache_max_age_hours", 24)
    app.setdefault("auth_username", None)
    app.setdefault("auth_password", None)

    return cfg


config = load_config(CONFIG_PATH)

# --- AI Config ---
STT_BACKEND = config['ai']['stt_backend']
TRY_YOUTUBE_SUBS = config['ai']['try_youtube_subs_first']
GROQ_MODEL = config['ai']['groq_model']
GROQ_LANGUAGE = config['ai']['groq_language']
GROQ_TIMEOUT = config['ai']['groq_timeout_seconds']
GROQ_RETRIES = config['ai']['groq_retries']
WHISPER_MODEL_SIZE = config['ai']['whisper_model']
WHISPER_MODEL_CPU = config['ai']['whisper_model_cpu']
WHISPER_DEVICE = config['ai']['whisper_device']
WHISPER_COMPUTE_TYPE = config['ai']['whisper_compute_type']
VAD_FILTER = config['ai']['vad_filter']
AUDIO_BITRATE_KBPS = config['ai']['audio_extract_bitrate_kbps']

LLM_BACKEND = config['ai']['llm_backend']
TEMPERATURE = config['ai']['temperature']
GROQ_LLM_MODEL = config['ai']['groq_llm_model']
GROQ_MAX_CHARS = config['ai']['groq_max_chars_single_call']
GROQ_TPM_LIMIT = config['ai']['groq_tpm_limit']
GROQ_TPM_SAFETY = config['ai']['groq_tpm_safety_margin']
GROQ_MAX_WAIT = config['ai']['groq_rate_limit_max_wait_seconds']
OLLAMA_MODEL = config['ai']['ollama_model']
OLLAMA_RETRIES = config['ai']['ollama_retries']
OLLAMA_RETRY_BASE = config['ai']['ollama_retry_base_seconds']
# Batas waktu satu panggilan Ollama (detik). Model 14B di GPU 8 GB bisa lambat
# sekali saat offload ke RAM; 600s cukup longgar tapi tetap memutus hang.
OLLAMA_TIMEOUT = config['ai'].get('ollama_timeout_seconds', 600)
MAX_PARALLEL_CHUNKS = config['ai']['max_parallel_chunks']

# --- App Config ---
OUTPUT_DIR = PROJECT_ROOT / config['app']['output_dir']
MAX_VIDEO_MINUTES = config['app']['max_video_minutes']
MAX_CONCURRENT_JOBS = config['app']['max_concurrent_jobs']
CUT_WORKERS = config['app']['cut_workers']
CACHE_TRANSCRIPTS = config['app']['cache_transcripts']
CACHE_MAX_AGE_HOURS = config['app']['cache_max_age_hours']
AUTH_USERNAME = config['app']['auth_username']
AUTH_PASSWORD = config['app']['auth_password']

# --- API Keys: .env sebagai sumber awal (JANGAN commit). Key yang di-set
# --- user lewat panel Settings disimpan di settings_runtime.json (juga tidak
# --- di-commit, lihat .gitignore).
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
RUNTIME_SETTINGS_PATH = PROJECT_ROOT / "settings_runtime.json"


def load_runtime_settings() -> dict:
    """Setelan user dari panel Settings. Dibaca tiap pemakaian, jadi perubahan
    langsung aktif tanpa restart. File hilang/korup → {} (aman)."""
    try:
        return json.loads(RUNTIME_SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_runtime_settings(updates: dict) -> dict:
    """Merge & simpan setelan user. Mengembalikan isi lengkap setelah simpan."""
    merged = load_runtime_settings()
    merged.update(updates)
    RUNTIME_SETTINGS_PATH.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return merged


def get_groq_key() -> Optional[str]:
    """Kunci Groq aktif: key dari panel Settings menang, .env sebagai fallback."""
    key = load_runtime_settings().get("groq_api_key")
    return key or os.environ.get("GROQ_API_KEY")


def has_groq() -> bool:
    return bool(get_groq_key())


def get_backend(kind: str) -> str:
    """Backend aktif (kind: 'stt'|'llm'): setelan user menang, config.yaml
    sebagai default. Dipakai semua titik keputusan agar panel Settings efek
    langsung."""
    val = load_runtime_settings().get(f"{kind}_backend")
    return val or (STT_BACKEND if kind == "stt" else LLM_BACKEND)


# ==========================================
# 2b. Runtime Config — single source of truth untuk semua parameter
# ==========================================
class RuntimeConfig:
    """Konfigurasi terpadu: runtime settings (settings_runtime.json) > config.yaml > default.
    Semua akses via get(path) atau property; reload() dipanggil POST /config."""

    def __init__(self):
        self._config = config  # config.yaml (dict)
        self._runtime: Dict = {}
        self.reload()

    def reload(self):
        self._runtime = load_runtime_settings()

    def _get_runtime(self, path: str, default=None):
        """Ambil dari runtime settings pakai dot-path: 'audio_processing.vad_threshold_db'.
        File runtime menyimpan key FLAT ("audio_processing.vad_threshold_db" di level
        atas), jadi cek flat dulu; lookup nested untuk kompatibilitas."""
        flat = self._runtime.get(path)
        if flat is not None:
            return flat
        cur = self._runtime
        for part in path.split('.'):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def _get_yaml(self, path: str, default=None):
        cur = self._config
        for part in path.split('.'):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def get(self, path: str, default=None):
        """Priority: runtime > yaml > default."""
        val = self._get_runtime(path)
        if val is not None:
            return val
        val = self._get_yaml(path)
        if val is not None:
            return val
        return default

    # ----- Convenience properties (pakai di kode pengganti konstanta) -----
    @property
    def api(self):
        return self._section("api")

    @property
    def audio_processing(self):
        return self._section("audio_processing")

    @property
    def video(self):
        return self._section("video")

    @property
    def clips(self):
        return self._section("clips")

    @property
    def advanced(self):
        return self._section("advanced")

    def _section(self, prefix: str):
        """Return object dengan __getattr__ -> get(f'{prefix}.{attr}')."""
        class Section:
            def __init__(self, parent, pfx):
                self._parent = parent
                self._pfx = pfx
            def __getattr__(self, name):
                return self._parent.get(f"{self._pfx}.{name}")
            def __getitem__(self, name):
                return self.__getattr__(name)
            def get(self, name, default=None):
                return self._parent.get(f"{self._pfx}.{name}", default)
        return Section(self, prefix)

    # Backward-compat flat keys for existing code
    def __getattr__(self, name):
        # Allow cfg.groq_api_key, cfg.stt_backend, cfg.llm_backend
        return self.get(name)


# Global instance
runtime_cfg = RuntimeConfig()

# Helper function for backward compat
def get_cfg(path: str, default=None):
    return runtime_cfg.get(path, default)


# ==========================================
# Peringatan (bukan crash): backend cloud tanpa key tetap bisa start; job
# akan gagal jelas saat dijalankan, atau user set key dari panel Settings.
if get_backend("stt") == "groq" and not get_groq_key():
    logger.warning("stt_backend='groq' tapi kunci Groq belum ada. Set lewat panel Settings atau .env, atau pakai whisper lokal.")
if get_backend("llm") == "groq" and not get_groq_key():
    logger.warning("llm_backend='groq' tapi kunci Groq belum ada. Set lewat panel Settings atau .env, atau pakai ollama.")

# --- Directories ---
OUTPUT_DIR.mkdir(exist_ok=True, parents=True)
CACHE_DIR = OUTPUT_DIR / "_transcript_cache"
CACHE_DIR.mkdir(exist_ok=True)
JOBS_DIR = OUTPUT_DIR / "clips"
JOBS_DIR.mkdir(exist_ok=True)
RESULTS_FILE = OUTPUT_DIR / "_last_results.json"

# --- Audio Processing Config ---
AUDIO_OUTPUT_DIR = PROJECT_ROOT / get_cfg('audio_processing.output_dir', 'output_audio')
AUDIO_OUTPUT_DIR.mkdir(exist_ok=True, parents=True)
AUDIO_CLEANING_CHAIN = get_cfg('audio_processing.cleaning_chain',
    "highpass=f=80,afftdn=nr=15:nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo"
)
# Tahap 1 = chain di atas (highpass + denoise + normalisasi, TANPA pergeseran
# waktu). Highpass membuang dengung frekuensi rendah (suara kendaraan);
# afftdn meredam noise stasioner.
# Tahap 2 (enable_filler_removal) = hapus gap/jeda + filler word ("eee", "aaa").
# Jeda dideteksi dari kata-kata Whisper lokal (jeda berisik pun terpotong),
# fallback silencedetect. Time base master BERGESER vs source — aman karena
# clean_audio_full menulis time_map.json (interval yang dipertahankan,
# koordinat source) dan generate_video_from_audio pakai peta itu.
AUDIO_ENABLE_FILLER_REMOVAL = get_cfg('audio_processing.enable_filler_removal', True)
VAD_MIN_SPEECH_DURATION = get_cfg('audio_processing.vad_min_speech_duration', 0.1)
VAD_MIN_SILENCE_DURATION = get_cfg('audio_processing.vad_min_silence_duration', 0.15)
VAD_THRESHOLD_DB = get_cfg('audio_processing.vad_threshold_db', -35)
VAD_MERGE_GAP = get_cfg('audio_processing.vad_merge_gap', 0.3)
# Jeda lebih pendek dari ini TIDAK dihapus (jeda alami kalimat tetap enak didengar).
SILENCE_REMOVE_MIN_DURATION = get_cfg('audio_processing.silence_remove_min_duration', 0.5)
# Kata dengan logprob rata-rata di bawah nilai ini dianggap halusinasi
# (umumnya muncul di daerah berisik tanpa vokal) dan TIDAK dihitung
# sebagai speech coverage saat gap removal.
WORD_LOGPROB_MIN = float(get_cfg('audio_processing.whisper_word_logprob_min', -0.8))
# Padding kedua ujung segmen speech saat concat: timestamp kata Whisper bisa
# meleset ±100-300 ms, tanpa padding ujung kata ikut terpotong.
SPEECH_EDGE_PAD = float(get_cfg('audio_processing.speech_edge_pad', 0.25))
# Konstanta snapping batas klip ke batas kalimat (lihat _snap_clip_boundaries).
SNAP_TOLERANCE = 4.0    # Maks detik batas klip boleh digeser ke batas kalimat.
PAUSE_SNAP_GAP = 0.35   # Jeda antar-kata >= ini dianggap batas frasa.
FILLER_WORDS = {str(w).lower() for w in get_cfg('audio_processing.filler_words', 
    ["eee", "ee", "aaa", "aa", "uh", "uhm", "ah", "eh", "hmm", "uhh", "umm", "err"]
)}
AUDIO_OUTPUT_FORMAT = get_cfg('audio_processing.output_format', 'mp3')
AUDIO_OUTPUT_BITRATE = get_cfg('audio_processing.output_bitrate', '192k')
AUTO_CLIP_MIN_DURATION = get_cfg('audio_processing.auto_clip_min_duration', 30)
AUTO_CLIP_MAX_DURATION = get_cfg('audio_processing.auto_clip_max_duration', 60)

# --- Hot reload: konstanta di atas hanya dievaluasi SEKALI saat import.
# refresh_config_globals() menugaskan ulang dari runtime settings supaya
# perubahan Settings aktif untuk job berikutnya tanpa restart backend.
# api.py memanggilnya tiap simpan (POST /config, /config/reset, /config/import).
# Batasan (sengaja): MAX_CONCURRENT_JOBS & OUTPUT_DIR dipakai saat import
# (semaphore/direktori), jadi tetap butuh restart.
_REFRESH_TABLE: List[Tuple[str, str, object]] = [
    ("STT_BACKEND", "ai.stt_backend", "groq"),
    ("TRY_YOUTUBE_SUBS", "ai.try_youtube_subs_first", True),
    ("GROQ_MODEL", "ai.groq_model", "whisper-large-v3"),
    ("GROQ_LANGUAGE", "ai.groq_language", "id"),
    ("GROQ_TIMEOUT", "ai.groq_timeout_seconds", 60),
    ("GROQ_RETRIES", "ai.groq_retries", 3),
    ("WHISPER_MODEL_SIZE", "ai.whisper_model", "medium"),
    ("WHISPER_MODEL_CPU", "ai.whisper_model_cpu", "small"),
    ("WHISPER_DEVICE", "ai.whisper_device", "cuda"),
    ("WHISPER_COMPUTE_TYPE", "ai.whisper_compute_type", "float16"),
    ("VAD_FILTER", "ai.vad_filter", True),
    ("AUDIO_BITRATE_KBPS", "ai.audio_extract_bitrate_kbps", 64),
    ("LLM_BACKEND", "ai.llm_backend", "groq"),
    ("TEMPERATURE", "ai.temperature", 0.3),
    ("GROQ_LLM_MODEL", "ai.groq_llm_model", "llama-3.3-70b-versatile"),
    ("GROQ_MAX_CHARS", "ai.groq_max_chars_single_call", 5000),
    ("GROQ_TPM_LIMIT", "ai.groq_tpm_limit", 12000),
    ("GROQ_TPM_SAFETY", "ai.groq_tpm_safety_margin", 0.75),
    ("GROQ_MAX_WAIT", "ai.groq_rate_limit_max_wait_seconds", 8),
    ("OLLAMA_MODEL", "ai.ollama_model", "qwen2.5:14b"),
    ("OLLAMA_RETRIES", "ai.ollama_retries", 3),
    ("OLLAMA_RETRY_BASE", "ai.ollama_retry_base_seconds", 2),
    ("MAX_PARALLEL_CHUNKS", "ai.max_parallel_chunks", 2),
    ("MAX_VIDEO_MINUTES", "app.max_video_minutes", 180),
    ("CUT_WORKERS", "app.cut_workers", 3),
    ("CACHE_TRANSCRIPTS", "app.cache_transcripts", True),
    ("CACHE_MAX_AGE_HOURS", "app.cache_max_age_hours", 24),
    ("AUDIO_CLEANING_CHAIN", "audio_processing.cleaning_chain",
     "highpass=f=80,afftdn=nr=15:nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo"),
    ("AUDIO_ENABLE_FILLER_REMOVAL", "audio_processing.enable_filler_removal", True),
    ("VAD_MIN_SPEECH_DURATION", "audio_processing.vad_min_speech_duration", 0.1),
    ("VAD_MIN_SILENCE_DURATION", "audio_processing.vad_min_silence_duration", 0.15),
    ("VAD_THRESHOLD_DB", "audio_processing.vad_threshold_db", -35),
    ("VAD_MERGE_GAP", "audio_processing.vad_merge_gap", 0.3),
    ("SILENCE_REMOVE_MIN_DURATION", "audio_processing.silence_remove_min_duration", 0.5),
    ("AUDIO_OUTPUT_FORMAT", "audio_processing.output_format", "mp3"),
    ("AUDIO_OUTPUT_BITRATE", "audio_processing.output_bitrate", "192k"),
]


def refresh_config_globals() -> None:
    """Tugaskan ulang konstanta modul dari runtime settings (runtime > yaml > default).
    Dipanggil api.py tiap simpan Settings; job berikutnya otomatis pakai nilai
    baru (termasuk reload model Whisper bila parameternya berubah)."""
    g = globals()
    for name, path, dflt in _REFRESH_TABLE:
        g[name] = get_cfg(path, dflt)
    g["WORD_LOGPROB_MIN"] = float(get_cfg("audio_processing.whisper_word_logprob_min", -0.8))
    g["SPEECH_EDGE_PAD"] = float(get_cfg("audio_processing.speech_edge_pad", 0.25))
    g["FILLER_WORDS"] = {str(w).lower() for w in get_cfg(
        "audio_processing.filler_words",
        ["eee", "ee", "aaa", "aa", "uh", "uhm", "ah", "eh", "hmm", "uhh", "umm", "err"])}
    # Model Whisper: bila parameternya berubah, ensure_whisper_model() akan
    # memuat ulang saat job berikutnya (marker _whisper_loaded tak cocok).

_whisper_loaded: Tuple[str, str, str] = ()

# ==========================================
# 3. CONTENT PROFILES & DURATION PRESETS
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

DURATION_PRESETS = {
    "60-90 detik (standar)": (60, 90),
    "90-180 detik (mendalam)": (90, 180),
    "Mix (variasi durasi 20-180 detik)": (20, 180),
    "Auto (AI tentukan durasi terbaik)": None,
}
DEFAULT_DURATION_PRESET = "Mix (variasi durasi 20-180 detik)"

ASPECT_RATIOS = {
    "9:16 Vertikal (Reels/TikTok)": (1080, 1920),
    "16:9 Horizontal (YouTube)": (1920, 1080),
    "1:1 Square (Instagram)": (1080, 1080),
    "4:5 Portrait (IG Feed)": (1080, 1350),
}
DEFAULT_ASPECT_RATIO = "9:16 Vertikal (Reels/TikTok)"

MIN_CLIPS_AUTO = 3
MAX_CLIPS_AUTO = 30


def estimate_num_clips(video_duration_seconds: Optional[float], min_dur: int, max_dur: int) -> int:
    """Perkirakan jumlah klip dari panjang video sumber.

    Target: ambil sebanyak mungkin momen bagus. Faktor kepadatan 1.2 (dulu 2.5)
    → satu klip per ~1.2x durasi rata-rata klip, jadi hampir seluruh durasi
    video jadi kandidat. Ini plafon kandidat; select_best_clips tetap menyaring
    kualitas + anti-overlap, jadi video pendek/miskin momen otomatis lebih sedikit.
    """
    if not video_duration_seconds or video_duration_seconds <= 0:
        return MIN_CLIPS_AUTO
    avg_clip_len = (min_dur + max_dur) / 2
    raw_estimate = video_duration_seconds / (avg_clip_len * 1.2)
    # Plafon dari Settings (clips.max_auto_clips); default = MAX_CLIPS_AUTO (behavior lama).
    cap = int(get_cfg('clips.max_auto_clips', MAX_CLIPS_AUTO))
    return int(max(MIN_CLIPS_AUTO, min(cap, round(raw_estimate))))


# ==========================================
# 4. MODEL LOADING & UTILITIES
# ==========================================
_whisper_lock = threading.Lock()


class _JobSlot:
    """Slot pemrosesan GPU (default 1) yang tahu SIAPA pemegangnya.

    Semaphore biasa tak bisa dicabut: kalau satu job macet (mis. yt-dlp/ollama
    hang), slotnya hilang selamanya dan semua job berikutnya ditolak. Dengan
    mencatat pemilik + waktu ambil, watchdog di api.py bisa mencabut slot milik
    job yang sudah tak berdenyut tanpa menunggu server di-restart.
    """

    def __init__(self, limit: int):
        self._sem = threading.Semaphore(max(1, int(limit)))
        self._lock = threading.Lock()
        self._owners: Dict[str, float] = {}

    def acquire(self, owner: str, timeout: float = 1.0) -> bool:
        if not self._sem.acquire(timeout=timeout):
            return False
        with self._lock:
            self._owners[owner] = time.time()
        return True

    def release(self, owner: Optional[str] = None) -> bool:
        """Lepas slot. `owner=None` = pemilik apa pun yang tertua (dipakai finally
        pipeline yang tak tahu id-nya). Return False bila tak ada yang dilepas."""
        with self._lock:
            if owner is None:
                if not self._owners:
                    return False
                owner = min(self._owners, key=self._owners.get)
            if owner not in self._owners:
                return False
            self._owners.pop(owner, None)
        self._sem.release()
        return True

    def force_release(self, owner: str) -> bool:
        """Cabut slot dari pemilik tertentu (watchdog job macet)."""
        with self._lock:
            if owner not in self._owners:
                return False
            self._owners.pop(owner, None)
        self._sem.release()
        return True

    def owner_of(self, owner: str) -> Optional[float]:
        with self._lock:
            return self._owners.get(owner)


_job_slot = _JobSlot(MAX_CONCURRENT_JOBS)


def release_job_slot(owner: str) -> bool:
    """Dipakai api.py untuk mencabut slot job yang macet."""
    return _job_slot.force_release(owner)


whisper_model = None
whisper_model_filler = None  # model kecil (tiny) khusus deteksi filler word
WHISPER_CPU_FALLBACK = False  # True bila model aktif berjalan di CPU (fallback)
if STT_BACKEND == "whisper":
    logger.info(f"STT backend = 'whisper' (lokal). Loading model ({WHISPER_MODEL_SIZE})...")
    try:
        whisper_model = WhisperModel(
            WHISPER_MODEL_SIZE, device=WHISPER_DEVICE, compute_type=WHISPER_COMPUTE_TYPE
        )
        _whisper_loaded = (WHISPER_MODEL_SIZE, WHISPER_DEVICE, WHISPER_COMPUTE_TYPE)
        logger.info(f"Whisper model loaded ({WHISPER_DEVICE}/{WHISPER_COMPUTE_TYPE})")
    except Exception as e:
        # Perangkat tanpa GPU (atau CUDA bermasalah): pakai model lebih kecil + int8
        # supaya transkripsi tetap jalan dan tidak lambat di CPU lemah.
        logger.warning(f"Whisper pada {WHISPER_DEVICE} gagal: {e}. Fallback ke CPU/{WHISPER_MODEL_CPU} (int8).")
        whisper_model = WhisperModel(WHISPER_MODEL_CPU, device="cpu", compute_type="int8")
        WHISPER_CPU_FALLBACK = True
        _whisper_loaded = (WHISPER_MODEL_CPU, "cpu", "int8")
else:
    logger.info(f"STT backend = 'groq' (cloud). Whisper lokal tidak dimuat.")


def stt_status() -> Dict[str, str]:
    """Jalur STT aktif saat ini — dipakai frontend untuk banner visibilitas
    (perangkat bisa melihat apakah transkripsi jalan di GPU, CPU, atau cloud)."""
    if get_backend("stt") != "whisper":
        return {"backend": "groq", "device": "cloud", "model": "whisper-large-v3"}
    device = "cpu" if WHISPER_CPU_FALLBACK else WHISPER_DEVICE
    model = WHISPER_MODEL_CPU if WHISPER_CPU_FALLBACK else WHISPER_MODEL_SIZE
    return {"backend": "whisper", "device": device, "model": model}


def llm_status() -> Dict[str, str]:
    """Jalur LLM aktif saat ini (untuk banner visibilitas di panel Settings)."""
    backend = get_backend("llm")
    if backend != "groq":
        return {"backend": "ollama", "note": "Ollama (lokal)"}
    if not get_groq_key():
        return {"backend": "groq", "note": "groq dipilih tapi belum ada key — isi API key di Settings"}
    return {"backend": "groq", "note": "Groq (cloud)"}


def ensure_whisper_model():
    """Pastikan model Whisper lokal terisi; muat lazy bila config semula groq
    (user baru switch ke whisper lewat panel Settings) — dengan fallback ke
    model kecil CPU bila GPU gagal. Muat ulang bila parameter model/perangkat
    berubah lewat Settings (marker _whisper_loaded tak cocok)."""
    global whisper_model, WHISPER_CPU_FALLBACK, _whisper_loaded
    wanted = (WHISPER_MODEL_SIZE, WHISPER_DEVICE, WHISPER_COMPUTE_TYPE)
    if whisper_model is not None and _whisper_loaded == wanted:
        return
    try:
        whisper_model = WhisperModel(
            WHISPER_MODEL_SIZE, device=WHISPER_DEVICE, compute_type=WHISPER_COMPUTE_TYPE
        )
        _whisper_loaded = wanted
    except Exception:
        whisper_model = WhisperModel(WHISPER_MODEL_CPU, device="cpu", compute_type="int8")
        WHISPER_CPU_FALLBACK = True
        _whisper_loaded = (WHISPER_MODEL_CPU, "cpu", "int8")


def _ensure_filler_model() -> Optional[WhisperModel]:
    """Muat model kecil (tiny) khusus deteksi filler word — jauh lebih cepat
    daripada model utama untuk tugas seadanya ini. Fallback ke model utama
    bila tiny gagal dimuat (mis. download gagal saat offline)."""
    global whisper_model_filler
    if whisper_model_filler is None:
        try:
            whisper_model_filler = WhisperModel(
                "tiny", device=WHISPER_DEVICE, compute_type=WHISPER_COMPUTE_TYPE
            )
            logger.info(f"Whisper model filler dimuat (tiny, {WHISPER_DEVICE}/{WHISPER_COMPUTE_TYPE})")
        except Exception as e:
            logger.warning(f"Gagal memuat model filler tiny ({e}); pakai model utama.")
            whisper_model_filler = whisper_model
    return whisper_model_filler


def transcribe_local(source_file: str, language: str) -> str:
    """Transkripsi via Whisper lokal, format "[start - end] teks" per segmen.

    Bila inferensi di GPU gagal (mis. cublas64_12.dll tak termuat walau model
    sempat dimuat saat startup), turun sekali ke CPU (model kecil, int8) supaya
    job tidak mati total — dulu kegagalan ini langsung mengembalikan error dan
    job berhenti.
    """
    global whisper_model, WHISPER_CPU_FALLBACK
    ensure_whisper_model()

    def _run(model: WhisperModel) -> str:
        with _whisper_lock:
            segments, _info = model.transcribe(
                source_file, beam_size=5,
                language=language,
                word_timestamps=True, vad_filter=VAD_FILTER,
            )
            return "".join(
                f"[{seg.start:.2f}s - {seg.end:.2f}s] {seg.text.strip()}\n"
                for seg in segments
            )

    try:
        return _run(whisper_model)
    except Exception as e:
        if whisper_model is None or WHISPER_DEVICE == "cpu":
            raise
        logger.warning(
            f"Whisper {WHISPER_DEVICE} gagal saat transkripsi: {e}. Fallback ke CPU/{WHISPER_MODEL_CPU} (int8)."
        )
        whisper_model = WhisperModel(WHISPER_MODEL_CPU, device="cpu", compute_type="int8")
        WHISPER_CPU_FALLBACK = True
        return _run(whisper_model)


@lru_cache(maxsize=1)
def get_video_encoder() -> str:
    """Deteksi NVENC hardware encoder."""
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=10
        )
        if "h264_nvenc" in result.stdout:
            logger.info("NVENC terdeteksi.")
            return "h264_nvenc"
    except Exception:
        pass
    logger.info("NVENC tidak tersedia, fallback ke libx264.")
    return "libx264"


def get_video_duration(path: str) -> Optional[float]:
    """Cek durasi video via ffprobe."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=15
        )
        return float(result.stdout.strip())
    except Exception:
        return None


# ==========================================
# 5. YOUTUBE SUBTITLE DOWNLOAD (STT shortcut - gratis, tanpa API)
# ==========================================
def try_youtube_subtitles(url: str, job_dir: Path, lang: str = "id") -> Optional[str]:
    """Download subtitle dari YouTube langsung (manual/auto-generated).

    Prioritas bahasa: `lang` yang diminta dulu, baru 'en' sebagai fallback bila
    bahasa itu tak tersedia. Memilih file VTT yang BENAR-BENAR cocok bahasanya
    (yt-dlp menamai file `yt_subs.<lang>.vtt`), bukan file pertama hasil glob —
    dulu ini bikin transkrip 'en' terpakai walau video berbahasa lain.
    Return format standar: '[start.00s - end.00s] text' per baris, atau None."""
    if not url or not url.startswith("http"):
        return None

    # Bahasa yang diminta lebih dulu, 'en' hanya sebagai cadangan (tanpa duplikat).
    lang_pref = [lang] + (["en"] if lang != "en" else [])
    sub_path = str(job_dir / "yt_subs")
    ydl_opts = {
        'writesubtitles': True,
        'writeautomaticsub': True,
        'subtitleslangs': lang_pref,
        'subtitlesformat': 'vtt',
        'skip_download': True,
        'outtmpl': sub_path,
        'quiet': True,
        'no_warnings': True,
        # Cookies dari Edge: tampil sebagai user login → YouTube jauh lebih jarang
        # membalas HTTP 429 utk unduhan subtitle. Kalau ekstraksi cookies gagal
        # (browser terkunci/profil tak ketemu), yt-dlp tetap jalan tanpa cookies.
        'cookiesfrombrowser': ('edge',),
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
    except Exception as e:
        # Ekstraksi cookies Edge bisa gagal (browser mengunci DB cookies saat
        # terbuka, profil tak ketemu). Jangan langsung menyerah — coba ulang
        # tanpa cookies sebelum jatuh ke transkripsi Groq.
        logger.info(f"YouTube subtitle (dengan cookies Edge) gagal: {e} → coba tanpa cookies")
        ydl_opts.pop('cookiesfrombrowser', None)
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
        except Exception as e2:
            logger.info(f"YouTube subtitle tidak tersedia: {e2}")
            return None

    # Cari file VTT yang terdownload
    vtt_files = list(job_dir.glob("yt_subs*.vtt"))
    if not vtt_files:
        logger.info("YouTube subtitle: tidak ada file VTT terunduh.")
        return None

    # Pilih VTT sesuai prioritas bahasa (yt-dlp: yt_subs.<lang>.vtt).
    chosen: Optional[Path] = None
    chosen_lang: Optional[str] = None
    for want in lang_pref:
        for f in vtt_files:
            # nama contoh: yt_subs.id.vtt / yt_subs.en.vtt
            if f.name.split('.')[-2:-1] == [want]:
                chosen, chosen_lang = f, want
                break
        if chosen:
            break
    if chosen is None:  # tak ada yang cocok → pakai apa adanya, catat bahasanya
        chosen = vtt_files[0]
        parts = chosen.name.split('.')
        chosen_lang = parts[-2] if len(parts) >= 3 else "?"

    # Parse VTT ke format transkrip standar
    try:
        import webvtt
        transcript_lines = []
        captions = webvtt.read(str(chosen))
        for caption in captions:
            start_sec = _vtt_time_to_seconds(caption.start)
            end_sec = _vtt_time_to_seconds(caption.end)
            text = caption.text.replace('\n', ' ').strip()
            if text and not text.startswith('['):  # Skip metadata lines
                transcript_lines.append(f"[{start_sec:.2f}s - {end_sec:.2f}s] {text}")

        # Cleanup file VTT
        for f in job_dir.glob("yt_subs*"):
            f.unlink(missing_ok=True)

        if transcript_lines:
            if chosen_lang != lang:
                logger.warning(
                    f"YouTube subtitle: bahasa '{lang}' tidak tersedia, "
                    f"memakai '{chosen_lang}' ({len(transcript_lines)} baris)."
                )
            else:
                logger.info(
                    f"YouTube subtitle '{chosen_lang}' berhasil diambil "
                    f"({len(transcript_lines)} baris)."
                )
            return "\n".join(transcript_lines) + "\n"

    except ImportError:
        logger.warning("webvtt-py tidak terinstall, skip YouTube subtitle.")
    except Exception as e:
        logger.warning(f"Gagal parse VTT: {e}")

    # Cleanup
    for f in job_dir.glob("yt_subs*"):
        f.unlink(missing_ok=True)
    return None


def _vtt_time_to_seconds(time_str: str) -> float:
    """Convert VTT time format (HH:MM:SS.mmm) ke seconds."""
    parts = time_str.split(':')
    if len(parts) == 3:
        h, m, s = parts
        return float(h) * 3600 + float(m) * 60 + float(s)
    elif len(parts) == 2:
        m, s = parts
        return float(m) * 60 + float(s)
    return float(time_str)


# ==========================================
# 6b. AUDIO PROCESSING (Full Clear Audio + VAD Filler Removal)
# ==========================================
def clean_audio_full(input_path: str, output_path: str, job_id: str = "",
                     time_map_path: Optional[str] = None,
                     language: Optional[str] = None,
                     progress_cb: Optional[Callable[[float, str], None]] = None) -> bool:
    """
    Bersihkan audio penuh (full duration) dalam 2 tahap:
    1. Denoise (afftdn) + normalisasi loudness (loudnorm) — TANPA pergeseran
       waktu, jadi timeline source == timeline stage1.
    2. Bila enable_filler_removal: hapus gap kosong + filler word
       ("eee", "aaa", "uh"). Speech coverage utamakan word-level Whisper
       lokal (jeda yang berisi noise ikut terpotong); fallback ke energy
       threshold (silencedetect) bila model lokal tak tersedia. Lalu concat
       segmen yang tersisa -> master audio (time-bergeser). time_map.json
       (interval dipertahankan, koordinat source) ditulis beriringan agar
       Generate Video bisa menerjemahkan ulang timestamp master -> source.
       Bila nonaktif, ditulis peta identitas ([[0, dur]]) agar downstream
       selalu bisa mengandalkan peta.

    Return True jika berhasil.
    """
    import tempfile

    log_prefix = f"[{job_id}] " if job_id else ""
    # Lapor sub-progress ke pipeline (nol = tak ada pemanggil, aman).
    # Fraksi relatif (0-1) di stage cleaning — pipeline memetakannya ke pita %.
    def _p(frac: float, msg: str) -> None:
        if progress_cb:
            progress_cb(frac, msg)

    logger.info(f"{log_prefix}Memulai audio cleaning: {input_path} -> {output_path}")
    _p(0.05, "🧼 Membersihkan audio: denoise & normalisasi (ffmpeg)...")

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp1:
        temp_stage1 = tmp1.name

    # Tahap 1: denoise + normalisasi (tanpa silenceremove -> tak ada pergeseran)
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", input_path,
             "-af", AUDIO_CLEANING_CHAIN,
             "-c:a", "pcm_s16le", temp_stage1],
            capture_output=True, check=True, timeout=600,
        )
    except subprocess.CalledProcessError as e:
        logger.error(f"{log_prefix}Tahap 1 gagal: {(e.stderr or b'').decode('utf-8', 'ignore')[-300:]}")
        _cleanup_file(temp_stage1)
        return False
    except Exception as e:
        logger.error(f"{log_prefix}Tahap 1 error: {e}")
        _cleanup_file(temp_stage1)
        return False

    source_dur = get_video_duration(temp_stage1) or 0.0

    if not AUDIO_ENABLE_FILLER_REMOVAL:
        # Tanpa pemotongan: cukup re-encode stage1 ke format output.
        _p(0.5, "🧼 Menyimpan hasil denoise (tanpa pemotongan)...")
        ok = _reencode_to_output(temp_stage1, output_path, job_id)
        _write_time_map(time_map_path, source_dur, identity=True)
        _cleanup_file(temp_stage1)
        return ok

    # Tahap 2a: gap detection via Silero VAD (cepat, < 2 detik).
    # Ganti full Whisper transcription yang dulu (5-10 menit) hanya untuk
    # tahu "di mana ada suara".
    _p(0.3, "🔍 Mendeteksi jeda hening (Silero VAD)...")
    kept = _detect_speech_vad(temp_stage1, log_prefix, source_dur)
    if not kept:
        # VAD gagal: fallback ke energy threshold (silencedetect).
        kept = _detect_kept_speech_segments(temp_stage1, source_dur, log_prefix)
    _p(0.45, f"VAD: {len(kept)} segmen speech terdeteksi — mencari filler word...")

    # Tahap 2b: filler word (best-effort; Whisper hanya di segmen speech,
    # bukan audio penuh — lebih cepat karena audio lebih pendek).
    _p(0.5, f"🔊 Mencari filler word ({len(kept)} segmen speech)...")
    filler_intervals = _detect_filler_in_kept(temp_stage1, kept, language, log_prefix)
    if filler_intervals:
        kept = _subtract_intervals(kept, filler_intervals)

    # Gabungkan potongan yang terlalu rapat, buang segmen sisa < 50 ms
    kept = _merge_close_segments(kept, VAD_MERGE_GAP)
    kept = [(max(0.0, s), min(source_dur, e)) for s, e in kept if (e - s) > 0.05]
    # Padding ujung + simpan kepala file: timestamp kata Whisper meleset
    # ±beberapa desidetik, jadi tiap segmen diperlebar agar akhir/pemulaan
    # kata tidak terpotong saat concat. Bila kata pertama mulai dekat 0
    # (mis. rekaman dibuka "Bismillah..."), jangan buang kepala file.
    padded: List[Tuple[float, float]] = []
    for s, e in kept:
        s = max(0.0, s - SPEECH_EDGE_PAD)
        e = min(source_dur, e + SPEECH_EDGE_PAD)
        if padded and s <= padded[-1][1]:
            padded[-1] = (padded[-1][0], e)
        else:
            padded.append((s, e))
    kept = padded
    if kept and kept[0][0] <= SILENCE_REMOVE_MIN_DURATION:
        kept[0] = (0.0, kept[0][1])

    if not kept:
        logger.warning(f"{log_prefix}Tidak ada speech terdeteksi — pakai stage1 tanpa potongan.")
        ok = _reencode_to_output(temp_stage1, output_path, job_id)
        _write_time_map(time_map_path, source_dur, identity=True)
        _cleanup_file(temp_stage1)
        return ok

    _p(0.7, f"✂️ Memotong & menggabungkan {len(kept)} segmen speech (ffmpeg)...")
    ok = _concat_speech_segments(temp_stage1, output_path, kept, job_id)
    if not ok:
        logger.warning(f"{log_prefix}Concat gagal, fallback ke stage1 tanpa potongan.")
        ok = _reencode_to_output(temp_stage1, output_path, job_id)
        _write_time_map(time_map_path, source_dur, identity=True)
        _cleanup_file(temp_stage1)
        return ok

    master_dur = sum(e - s for s, e in kept)
    _write_time_map(time_map_path, source_dur, intervals=kept, master_duration=master_dur)
    _cleanup_file(temp_stage1)
    logger.info(
        f"{log_prefix}Audio cleaning selesai: {len(kept)} segmen, "
        f"source {source_dur:.1f}s -> master {master_dur:.1f}s"
    )
    _p(0.95, f"✅ Audio bersih selesai: {len(kept)} segmen, {master_dur/60:.0f} mnt (dari {source_dur/60:.0f} mnt)")
    return True


def _cleanup_file(path: str) -> None:
    """Hapus file temp bila masih ada."""
    if path and os.path.exists(path):
        try:
            os.unlink(path)
        except OSError:
            pass


def _reencode_to_output(input_path: str, output_path: str, job_id: str = "") -> bool:
    """Re-encode wav stage1 ke format output (mp3) tanpa pemotongan waktu."""
    log_prefix = f"[{job_id}] " if job_id else ""
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", input_path,
             "-c:a", "libmp3lame", "-b:a", AUDIO_OUTPUT_BITRATE, output_path],
            capture_output=True, check=True, timeout=300,
        )
        return True
    except Exception as e:
        logger.error(f"{log_prefix}Re-encode gagal: {e}; fallback copy file mentah.")
        shutil.copy2(input_path, output_path)
        return False


def _detect_kept_speech_segments(audio_path: str, total_dur: float,
                                 log_prefix: str = "") -> List[Tuple[float, float]]:
    """Deteksi segmen speech via ffmpeg silencedetect (komplemen dari jeda).

    Jeda lebih pendek dari SILENCE_REMOVE_MIN_DURATION TIDAK dipotong (jeda
    alami antar-kalimat tetap enak didengar). Mengembalikan segmen yang
    menutupi penuh [0, total_dur]; total_dur==0 -> segmen kosong.
    """
    if not total_dur:
        return []

    cmd = [
        "ffmpeg", "-i", audio_path,
        "-af", f"silencedetect=noise={VAD_THRESHOLD_DB}dB:d={SILENCE_REMOVE_MIN_DURATION}",
        "-f", "null", "-",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except Exception as e:
        logger.warning(f"{log_prefix}silencedetect gagal: {e}; gap removal dilewati.")
        return [(0.0, total_dur)]

    # Parse stderr: "silence_start: X" berpasangan dengan "silence_end: Y".
    # start tanpa end berarti jeda berlanjut sampai akhir file.
    silences: List[Tuple[float, float]] = []
    open_start: Optional[float] = None
    for line in result.stderr.splitlines():
        m_start = re.search(r"silence_start:\s*([\d.]+)", line)
        m_end = re.search(r"silence_end:\s*([\d.]+)", line)
        if m_start:
            if open_start is not None:
                silences.append((open_start, total_dur))
            open_start = float(m_start.group(1))
        elif m_end and open_start is not None:
            silences.append((open_start, float(m_end.group(1))))
            open_start = None
    if open_start is not None:
        silences.append((open_start, total_dur))

    # Komplemen: kept = [0, total_dur] dikurangi semua jeda.
    kept: List[Tuple[float, float]] = []
    cursor = 0.0
    for s, e in silences:
        s, e = max(0.0, s), min(total_dur, e)
        if s > cursor:
            kept.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < total_dur:
        kept.append((cursor, total_dur))

    logger.info(
        f"{log_prefix}silencedetect: {len(silences)} jeda >={SILENCE_REMOVE_MIN_DURATION}s "
        f"dipotong -> {len(kept)} segmen speech."
    )
    return kept or [(0.0, total_dur)]


def _detect_speech_vad(audio_path: str, log_prefix: str = "", total_dur: float = 0.0) -> List[Tuple[float, float]]:
    """Deteksi interval speech via Silero VAD (cepat, < 2 detik).

    Ganti transkripsi Whisper penuh hanya untuk cari "di mana ada suara".
    Return: [(start_sec, end_sec), ...] dalam koordinat source.
    """
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import get_speech_timestamps, VadOptions

    try:
        audio = decode_audio(audio_path, sampling_rate=16000)
        vad_options = VadOptions(
            min_speech_duration_ms=int(VAD_MIN_SPEECH_DURATION * 1000),
            min_silence_duration_ms=int(max(SILENCE_REMOVE_MIN_DURATION, VAD_MIN_SILENCE_DURATION) * 1000),
        )
        timestamps = get_speech_timestamps(audio, vad_options, sampling_rate=16000)
        # get_speech_timestamps return di satuan samples@16kHz, bukan ms
        intervals = [(ts["start"] / 16000.0, ts["end"] / 16000.0) for ts in timestamps]
        if total_dur:
            intervals = [(max(0.0, s), min(total_dur, e)) for s, e in intervals if (e - s) > 0.05]
        intervals = _merge_close_segments(intervals, VAD_MERGE_GAP)
        logger.info(f"{log_prefix}VAD (Silero): {len(intervals)} segmen speech terdeteksi")
        return intervals or [(0.0, total_dur)]
    except Exception as e:
        logger.warning(f"{log_prefix}VAD gagal ({e}), fallback silencedetect")
        return []


def _transcribe_words_local(audio_path: str, language: Optional[str],
                            log_prefix: str = "", total_dur: float = 0.0,
                            model: Optional[WhisperModel] = None) -> Optional[List[Dict]]:
    """Satu transkripsi Whisper lokal untuk keperluan pembersihan audio.

    Dipakai untuk deteksi filler word (gap detection sekarang pakai VAD).
    vad_filter=True + tanpa kondisional teks sebelumnya supaya daerah
    berisik tanpa vokal (suara kendaraan, dengung) tidak dihalusinasikan
    menjadi kata. `model` opsional: pemanggil bisa memakai model kecil
    (mis. filler) alih-alih model utama. Return [] jika transkripsi berhasil
    tapi tak ada kata; None jika model tak tersedia / gagal (fallback wajib).
    """
    global whisper_model
    m = model if model is not None else whisper_model
    if m is None:
        return None
    try:
        with _whisper_lock:
            segments, _info = m.transcribe(
                audio_path,
                beam_size=1,
                language=language or None,
                word_timestamps=True,
                vad_filter=True,
                condition_on_previous_text=False,
            )

        words: List[Dict] = []
        for seg in segments:
            for w in (getattr(seg, "words", None) or []):
                # logprob = avg_logprob per kata (0.0 bila tak ada di versi
                # lama faster-whisper; dianggap confiden).
                words.append({
                    "word": (w.word or "").strip(),
                    "start": max(0.0, w.start - 0.05),
                    "end": (min(w.end + 0.05, total_dur) if total_dur else w.end + 0.05),
                    "logprob": float(getattr(w, "avg_logprob", 0.0) or 0.0),
                })
        logger.info(f"{log_prefix}Whisper lokal: {len(words)} kata untuk pembersihan.")
        return words
    except Exception as e:
        logger.warning(f"{log_prefix}Transkripsi pembersihan gagal, fallback silencedetect: {e}")
        return None


def _speech_coverage_intervals(words: Optional[List[Dict]], log_prefix: str = "",
                               total_dur: float = 0.0) -> List[Tuple[float, float]]:
    """Bentuk segmen yang DIPERTAHANKAN dari coverage kata Whisper.

    Jeda >= SILENCE_REMOVE_MIN_DURATION dipotong — termasuk jeda yang
    berisi noise, karena di sana tak ada kata. Kata logprob-nya rendah
    (dibawah WORD_LOGPROB_MIN, tipikal halusinasi di daerah berisik)
    diabaikan supaya segmen noise tak lolos.
    """
    if not words:
        return []
    usable = [w for w in words if w["logprob"] >= WORD_LOGPROB_MIN]
    if not usable:
        return []
    kept = _merge_close_segments([(w["start"], w["end"]) for w in usable],
                                 SILENCE_REMOVE_MIN_DURATION)
    if total_dur:
        kept = [(max(0.0, s), min(total_dur, e)) for s, e in kept]
    kept = [(s, e) for s, e in kept if (e - s) > 0.05]
    dropped = len(words) - len(usable)
    logger.info(
        f"{log_prefix}speech coverage (whisper): {len(usable)} kata dipertahankan "
        f"({dropped} rendah-konfiden diabaikan) -> {len(kept)} segmen."
    )
    return kept


def _detect_filler_intervals_from_words(words: Optional[List[Dict]], log_prefix: str = "",
                                        total_dur: float = 0.0) -> List[Tuple[float, float]]:
    """Interval filler word ("eee", "aaa", "uh", ...) dari daftar kata.

    Best-effort: words=None (Whisper tak tersedia) -> [] (tetap lanjut
    dengan gap removal saja). Proteksi: bila total penghapusan > 35%
    durasi, curigai transkripsi salah dan filler removal di-skip.
    """
    if not FILLER_WORDS or not words:
        return []
    intervals: List[Tuple[float, float]] = []
    for w in words:
        token = re.sub(r"[^a-z0-9']", "", w["word"].lower())
        if not token or token not in FILLER_WORDS:
            continue
        intervals.append((w["start"], w["end"]))

    total_cut = sum(e - s for s, e in intervals)
    if total_dur and total_cut > 0.35 * total_dur:
        logger.warning(
            f"{log_prefix}Filler word: {total_cut:.0f}s dari {total_dur:.0f}s akan terpotong "
            f"(>35%) — transkripsi mencurigakan, filler removal di-skip."
        )
        return []
    if intervals:
        logger.info(f"{log_prefix}Filler word: {len(intervals)} kata dipotong ({total_cut:.1f}s total).")
    return intervals


def _detect_filler_in_kept(input_path: str, kept: List[Tuple[float, float]],
                           language: Optional[str], log_prefix: str = "") -> List[Tuple[float, float]]:
    """Deteksi filler word HANYA di segmen speech (lebih pendek dari audio penuh).

    1. Concat semua segmen kept → temp file (lebih pendek dari full audio)
    2. Whisper (beam=1) pada temp file → word-level timestamps
    3. Temukan filler → map position balik ke koordinat source
    Return: interval filler dalam koordinat SOURCE (untuk dikurangkan dari kept).
    """
    if not FILLER_WORDS or not kept:
        return []

    import tempfile
    _fd, tmp_concat = tempfile.mkstemp(suffix=".wav", prefix="clipai_filler_")
    os.close(_fd)
    if not _concat_speech_segments(input_path, tmp_concat, kept, log_prefix):
        return []

    try:
        concat_dur = sum(e - s for s, e in kept)
        # Model kecil (tiny) khusus filler — jauh lebih cepat dari model utama.
        words = _transcribe_words_local(tmp_concat, language, log_prefix, concat_dur,
                                        model=_ensure_filler_model())
        if not words:
            return []

        # Filler dalam koordinat concat
        filler_concat = _detect_filler_intervals_from_words(words, log_prefix, concat_dur)
        if not filler_concat:
            return []

        # Map concat → source: build lookup (concat_offset, concat_end, source_start)
        bounds = []
        offset = 0.0
        for s, e in kept:
            seg_len = e - s
            bounds.append((offset, offset + seg_len, s))
            offset += seg_len

        source_fillers: List[Tuple[float, float]] = []
        for fs, fe in filler_concat:
            for cb_start, cb_end, src_start in bounds:
                if cb_start <= fs < cb_end:
                    source_fillers.append((
                        src_start + max(0.0, fs - cb_start),
                        src_start + max(0.0, fe - cb_start),
                    ))
                    break
        if source_fillers:
            logger.info(f"{log_prefix}Filler (via concat): {len(source_fillers)} kata terdeteksi")
        return source_fillers
    finally:
        if os.path.exists(tmp_concat):
            os.remove(tmp_concat)


def _merge_close_segments(segments: List[Tuple[float, float]], gap: float) -> List[Tuple[float, float]]:
    """Gabung segmen berurutan yang jaraknya < gap."""
    merged: List[Tuple[float, float]] = []
    for s, e in segments:
        if merged and s - merged[-1][1] < gap:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return merged


def _subtract_intervals(kept: List[Tuple[float, float]],
                        removed: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Kurangkan interval `removed` (filler word) dari segmen `kept`."""
    if not removed:
        return kept
    removed = sorted(removed)
    result: List[Tuple[float, float]] = []
    for s, e in kept:
        cursor = s
        for r_s, r_e in removed:
            if r_e <= s or r_s >= e:
                continue
            if r_s > cursor:
                result.append((cursor, r_s))
            cursor = max(cursor, r_e)
        if cursor < e:
            result.append((cursor, e))
    return result


def _write_time_map(path: Optional[str], source_dur: float,
                    intervals: Optional[List[Tuple[float, float]]] = None,
                    master_duration: Optional[float] = None,
                    identity: bool = False) -> None:
    """Tulis time_map.json: interval yang DIPERTAHANKAN dalam koordinat source.

    Peta master->source: waktu master t berjalan sekuensial melewati interval
    (jumlah durasi kumulatif). File hilang/invalid di-treat sebagai identitas
    (tak ada pergeseran) oleh consumer (Generate Video).
    """
    if not path:
        return
    if intervals is None:
        intervals = [(0.0, source_dur)] if identity else []
    data = {
        "intervals": [[round(s, 3), round(e, 3)] for s, e in intervals],
        "source_duration": round(source_dur, 3),
        "master_duration": round(
            master_duration if master_duration is not None
            else sum(e - s for s, e in intervals), 3),
    }
    try:
        Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning(f"Gagal menulis time_map: {e}")


def _concat_speech_segments(input_path: str, output_path: str,
                           segments: List[Tuple[float, float]], job_id: str = "") -> bool:
    """Concat segmen speech menggunakan ffmpeg filter complex (trim + concat)."""
    log_prefix = f"[{job_id}] " if job_id else ""

    if not segments:
        shutil.copy2(input_path, output_path)
        return True

    n = len(segments)
    filter_parts = [
        f"[0:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS[a{i}]"
        for i, (start, end) in enumerate(segments)
    ]
    concat_inputs = "".join(f"[a{i}]" for i in range(n))
    filter_parts.append(f"{concat_inputs}concat=n={n}:v=0:a=1[outa]")
    filter_complex = ";".join(filter_parts)

    try:
        cmd = [
            "ffmpeg", "-y", "-i", input_path,
            "-filter_complex", filter_complex,
            "-map", "[outa]",
            "-c:a", "libmp3lame", "-b:a", AUDIO_OUTPUT_BITRATE,
            output_path
        ]
        subprocess.run(cmd, capture_output=True, check=True, timeout=600)
        return True
    except subprocess.CalledProcessError as e:
        logger.error(f"{log_prefix}Concat gagal: {(e.stderr or b'').decode('utf-8', 'ignore')[-300:]}")
        return False
    except Exception as e:
        logger.error(f"{log_prefix}Concat error: {e}")
        return False

def extract_audio_from_source(source: str, output_path: str, job_id: str = "") -> bool:
    """
    Ekstrak audio dari video file atau URL (YouTube).
    Return True jika berhasil.
    """
    log_prefix = f"[{job_id}] " if job_id else ""
    
    if source.startswith("http"):
        # YouTube / URL: download audio only via yt-dlp
        try:
            ydl_opts = {
                'format': 'bestaudio/best',
                'outtmpl': output_path.replace('.mp3', '.%(ext)s'),
                'postprocessors': [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }],
                'quiet': True,
                'no_warnings': True,
            }
            import yt_dlp
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([source])
            logger.info(f"{log_prefix}Download audio dari URL selesai")
            return True
        except Exception as e:
            logger.error(f"{log_prefix}Download audio gagal: {e}")
            return False
    else:
        # File lokal: ekstrak audio via ffmpeg
        try:
            subprocess.run([
                "ffmpeg", "-y", "-i", source,
                "-vn", "-c:a", "libmp3lame", "-b:a", "192k",
                output_path
            ], capture_output=True, check=True, timeout=120)
            logger.info(f"{log_prefix}Ekstrak audio dari file lokal selesai")
            return True
        except Exception as e:
            logger.error(f"{log_prefix}Ekstrak audio gagal: {e}")
            return False


# ==========================================
# 6c. AUDIO TRANSCRIPTION WITH WORD TIMESTAMPS
# ==========================================
# Paralel chunking: audio >10 menit dipotong ~5 menit/chunk, ditranskrip
# serentak oleh 4 thread, lalu di-stitch dengan offset. Tanpa _whisper_lock
# karena ctranslate2 thread-safe — lock justru akan meng-serialkan.
WHISPER_CHUNK_SEC = 300          # 1 chunk = 5 menit
WHISPER_MAX_WORKERS = 4


def _heartbeat_ticker(progress_cb: Optional[Callable[[float, str], None]],
                      frac: float, base_desc: str,
                      interval: int = 25, log_prefix: str = "") -> threading.Event:
    """Thread pengaman: selagi operasi panjang (ffmpeg/Whisper/Groq) berjalan,
    update progress tiap `interval` detik supaya (a) user melihat "masih hidup",
    (b) watchdog API tak mencabut job karena heartbeat lama tak ter-update.
    Return Event yang di-set untuk menghentikan thread."""
    stop = threading.Event()
    if not progress_cb:
        return stop

    def _loop() -> None:
        n = 0
        t0 = time.time()
        while not stop.wait(interval):
            n += 1
            el = int(time.time() - t0)
            mm, ss = divmod(el, 60)
            progress_cb(min(frac + 0.01 * n, 0.99),
                        f"{base_desc} — berjalan {mm}m {ss:02d}s")

    t = threading.Thread(target=_loop, daemon=True)
    t.start()
    return stop


def _transcribe_chunked(audio_path: str, language: str, log_prefix: str = "",
                       progress_cb: Optional[Callable[[float, str], None]] = None
                       ) -> Optional[Tuple[str, List[Dict]]]:
    """Transkripsi paralel audio panjang. Return (transcript, words) atau None
    bila audio pendek (<= 1 chunk) / gagal — pemanggil wajib fallback serial."""
    global whisper_model
    if whisper_model is None:
        return None
    try:
        from faster_whisper.audio import decode_audio
        audio = decode_audio(audio_path, sampling_rate=16000)
        chunk_samples = WHISPER_CHUNK_SEC * 16000
        n_chunks = max(1, math.ceil(len(audio) / chunk_samples))
        if n_chunks <= 1:
            return None  # pendek: serial lebih efisien

        def _run(idx: int) -> Tuple[List[str], List[Dict]]:
            off = idx * WHISPER_CHUNK_SEC
            chunk = audio[idx * chunk_samples:(idx + 1) * chunk_samples]
            segs, _info = whisper_model.transcribe(
                chunk,
                beam_size=1,
                language=language,
                word_timestamps=True,
                vad_filter=VAD_FILTER,
            )
            lines, wds = [], []
            for seg in segs:
                lines.append(f"[{seg.start + off:.2f}s - {seg.end + off:.2f}s] {seg.text.strip()}")
                for w in (seg.words or []):
                    wds.append({
                        'word': w.word,
                        'start': w.start + off,
                        'end': w.end + off,
                        'confidence': w.probability,
                    })
            return lines, wds

        full_segments: List[str] = []
        words: List[Dict] = []
        # shortcut: kata di batas chunk bisa terbelah — tak masalah untuk
        # memotong klip; upgrade (overlap chunk) bila kualitas jadi masalah.
        with ThreadPoolExecutor(max_workers=min(WHISPER_MAX_WORKERS, n_chunks)) as pool:
            futures = [pool.submit(_run, i) for i in range(n_chunks)]
            # Heartbeat: transkripsi paralel bisa berlamaan — update tiap
            # 25 dtk agar watchdog tak mencabut job & user melihat "hidup".
            stop_hb = _heartbeat_ticker(
                progress_cb, 0.3, "🎙️ Transkripsi chunk paralel berjalan", log_prefix=log_prefix)
            try:
                for i, f in enumerate(futures):
                    lines, wds = f.result()  # urut indeks → urutan sudah benar
                    full_segments.extend(lines)
                    words.extend(wds)
                    logger.info(f"{log_prefix}Chunk {i + 1}/{n_chunks} selesai ({len(wds)} kata)")
                    if progress_cb:
                        progress_cb(0.3 + 0.6 * (i + 1) / n_chunks,
                                    f"🎙️ Chunk {i + 1}/{n_chunks} transkrip selesai ({len(wds)} kata)")
            finally:
                stop_hb.set()
        words.sort(key=lambda w: w['start'])
        return "\n".join(full_segments) + "\n", words
    except Exception as e:
        logger.warning(f"{log_prefix}Transkripsi paralel gagal ({e}), fallback serial.")
        return None


def transcribe_audio_full(audio_path: str, language: str, job_id: str = "",
                          progress_cb: Optional[Callable[[float, str], None]] = None) -> Tuple[str, List[Dict]]:
    """
    Transkripsi audio penuh dengan word-level timestamps.
    Return: (full_transcript_text, word_segments)
    
    word_segments = [{'word': '...', 'start': 1.23, 'end': 1.45, 'confidence': 0.99}, ...]
    
    progress_cb(frac, desc): opsional — fraksi relatif 0-1 di stage transkripsi.
    """
    log_prefix = f"[{job_id}] " if job_id else ""
    
    # Cek durasi + ukuran file: terlalu besar buat Groq → fallback Whisper lokal
    # (fix error 413 Payload Too Large)
    use_groq = get_backend("stt") == "groq"
    if use_groq:
        max_groq_sec = config['ai'].get('groq_max_audio_duration_sec', 300) or 0
        if max_groq_sec > 0:
            dur = get_video_duration(audio_path)
            if dur and dur > max_groq_sec:
                logger.info(f"{log_prefix}Audio {dur:.1f}s > batas Groq {max_groq_sec}s, fallback ke Whisper lokal")
                use_groq = False
        # Ukuran file juga bisa trigger 413 (Groq limit ~24MB)
        if use_groq:
            try:
                fsize_mb = os.path.getsize(audio_path) / (1024 * 1024)
                if fsize_mb > 20:
                    logger.info(f"{log_prefix}File {fsize_mb:.1f}MB > 20MB, fallback ke Whisper lokal")
                    use_groq = False
            except Exception:
                pass
    
    if use_groq:
        # Groq Whisper API - support word timestamps via verbose_json
        from groq import Groq
        client = Groq(api_key=get_groq_key(), timeout=GROQ_TIMEOUT)
        
        def _p(frac: float, msg: str) -> None:
            if progress_cb:
                progress_cb(frac, msg)

        try:
            # Upload + inference Groq memblokir thread — heartbeat agar
            # watchdog tidak menganggap job macet di stage transkripsi.
            stop_hb = _heartbeat_ticker(progress_cb, 0.3, "🎙️ Transkripsi Groq berjalan", log_prefix=log_prefix)
            _p(0.2, "🎙️ Mengirim audio ke Groq (Whisper API)...")
            try:
                with open(audio_path, "rb") as f:
                    response = client.audio.transcriptions.create(
                        file=(os.path.basename(audio_path), f.read()),
                        model=GROQ_MODEL,
                        language=language,
                        response_format="verbose_json",
                        timestamp_granularities=["word", "segment"]
                    )
            finally:
                stop_hb.set()
            _p(0.9, "🎙️ Hasil Groq diterima — merapikan word timestamps...")
            
            # Build full transcript text
            full_text = response.text if hasattr(response, 'text') else ""
            
            # Extract word timestamps
            words = []
            if hasattr(response, 'words') and response.words:
                for w in response.words:
                    words.append({
                        'word': w.get('word', '') if isinstance(w, dict) else w.word,
                        'start': w.get('start', 0) if isinstance(w, dict) else w.start,
                        'end': w.get('end', 0) if isinstance(w, dict) else w.end,
                        'confidence': w.get('confidence', 1.0) if isinstance(w, dict) else getattr(w, 'confidence', 1.0)
                    })
            
            # Also get segments for compatibility
            segments_text = []
            if hasattr(response, 'segments') and response.segments:
                for seg in response.segments:
                    s = seg.get('start', 0) if isinstance(seg, dict) else seg.start
                    e = seg.get('end', 0) if isinstance(seg, dict) else seg.end
                    t = seg.get('text', '') if isinstance(seg, dict) else seg.text
                    segments_text.append(f"[{s:.2f}s - {e:.2f}s] {t.strip()}")
            
            transcript_text = "\n".join(segments_text) + "\n" if segments_text else full_text
            logger.info(f"{log_prefix}Transkripsi Groq selesai: {len(words)} kata, {len(segments_text)} segmen")
            return transcript_text, words
            
        except Exception as e:
            logger.error(f"{log_prefix}Transkripsi Groq gagal: {e}")
            raise
    else:
        # Local Whisper (faster-whisper)
        global whisper_model
        ensure_whisper_model()

        def _p(frac: float, msg: str) -> None:
            if progress_cb:
                progress_cb(frac, msg)

        # Audio panjang di GPU: paralel chunking (~4x lebih cepat).
        # Hanya saat bukan CPU fallback (di CPU, thread konten GIL & inti).
        if not WHISPER_CPU_FALLBACK:
            _p(0.1, "🎙️ Transkripsi paralel chunking (5 mnt/chunk, 4 thread)...")
            parallel = _transcribe_chunked(audio_path, language, log_prefix, progress_cb)
            if parallel is not None:
                transcript_text, words = parallel
                logger.info(f"{log_prefix}Transkripsi lokal paralel selesai: {len(words)} kata")
                _p(1.0, f"✅ Transkripsi paralel selesai: {len(words)} kata")
                return transcript_text, words
            # pendek / gagal -> lanjut serial di bawah

        _p(0.1, "🎙️ Transkripsi lokal berjalan (ini tahap terlama)...")
        with _whisper_lock:
            # Transkripsi serial memblokir lama — heartbeat tiap 25 dtk agar
            # watchdog tidak mencabut job & user melihat "masih hidup".
            stop_hb = _heartbeat_ticker(progress_cb, 0.2, "🎙️ Transkripsi Whisper lokal berjalan", log_prefix=log_prefix)
            try:
                segments, info = whisper_model.transcribe(
                    audio_path,
                    beam_size=1,
                    language=language,
                    word_timestamps=True,
                    vad_filter=VAD_FILTER,
                )
            except Exception as e:
                logger.error(f"{log_prefix}Transkripsi lokal gagal: {e}")
                raise
            finally:
                stop_hb.set()

            full_segments = []
            words = []
            for seg in segments:
                full_segments.append(f"[{seg.start:.2f}s - {seg.end:.2f}s] {seg.text.strip()}")
                if seg.words:
                    for w in seg.words:
                        words.append({
                            'word': w.word,
                            'start': w.start,
                            'end': w.end,
                            'confidence': w.probability
                        })

            transcript_text = "\n".join(full_segments) + "\n"
            logger.info(f"{log_prefix}Transkripsi lokal selesai: {len(words)} kata, {len(full_segments)} segmen")
            _p(1.0, f"✅ Transkripsi lokal selesai: {len(words)} kata")
            return transcript_text, words


# ==========================================
# 6d. AUDIO LLM ANALYSIS (Auto Clips from Transcript)
# ==========================================
def analyze_audio_transcript(transcript: str, content_type: str, duration_mode: str,
                             job_id: str = "", progress_cb=None) -> List[Dict]:
    """
    Analisis transkrip audio untuk mencari momen-momen viral (auto clips).
    Mirip dengan video analysis tapi tanpa face tracking.
    """
    log_prefix = f"[{job_id}] " if job_id else ""
    
    profile = CONTENT_PROFILES.get(content_type, CONTENT_PROFILES["Lainnya"])
    dur_preset = DURATION_PRESETS.get(duration_mode, DURATION_PRESETS[DEFAULT_DURATION_PRESET])
    min_dur, max_dur = dur_preset if dur_preset else (20, 180)
    is_auto = dur_preset is None
    duration_instruction = (
        "Durasi tiap klip TIDAK harus seragam - pilih durasi paling pas (20-180 detik)."
        if is_auto else f"Durasi tiap klip WAJIB antara {min_dur}-{max_dur} detik."
    )
    
    # Hitung target clips
    # Untuk audio, kita estimasi dari panjang transkrip (kata)
    word_count = len(transcript.split())
    estimated_duration = word_count / 2.5  # ~150 wpm -> detik
    num_clips_target = estimate_num_clips(estimated_duration, min_dur, max_dur)
    
    # Smart chunking
    chunk_processor = SmartChunkProcessor(GROQ_MAX_CHARS, profile['overlap'])
    chunks = chunk_processor.split_transcript(transcript)
    
    logger.info(f"{log_prefix}Audio analysis: {len(chunks)} chunks, target {num_clips_target} clips")
    
    # Parallel analysis
    def _chunk_prog(c, t):
        logger.info(f"{log_prefix}Audio chunk {c}/{t} done")
        if progress_cb:
            progress_cb(c, t)

    all_clips = analyze_chunks_parallel(
        chunk_processor, chunks, profile, num_clips_target,
        duration_instruction,
        progress_cb=_chunk_prog
    )
    
    # Select best
    final_clips = select_best_clips(all_clips, num_clips_target, min_dur, max_dur)
    
    logger.info(f"{log_prefix}Audio analysis selesai: {len(final_clips)} clips terpilih")
    return final_clips


def _build_sentence_boundaries(word_segments: List[Dict]) -> List[float]:
    """Kumpulkan waktu batas kalimat/frasa dari kata-kata ber-timestamp.

    Batas = akhir kata yang diakhiri tanda baca (.!?,;:) ATAU titik tengah
    jeda antar-kata >= PAUSE_SNAP_GAP. Dipakai _snap_clip_boundaries agar
    klip mulai/selesai di tempat yang "rapi", bukan di tengah kalimat.
    """
    bounds = set()
    prev: Optional[Dict] = None
    for w in word_segments:
        text = (w.get("word") or "").strip()
        if text and text[-1] in ".!?,;:":
            bounds.add(round(float(w["end"]), 3))
        if prev is not None:
            gap = float(w["start"]) - float(prev["end"])
            if gap >= PAUSE_SNAP_GAP:
                bounds.add(round((float(prev["end"]) + float(w["start"])) / 2, 3))
        prev = w
    return sorted(bounds)


def _snap_clip_boundaries(clips: List[Dict], word_segments: List[Dict],
                          min_dur: int, max_dur: int, is_auto: bool,
                          log_prefix: str = "") -> List[Dict]:
    """Geser batas klip ke batas kalimat terdekat agar klip terasa utuh.

    LLM sering memilih window detik mentah di tengah kalimat. Di sini
    start digeser ke belakang (awal kalimat) dan end digeser ke depan
    (akhir kalimat), maksimal SNAP_TOLERANCE detik per sisi. Bila preset
    durasi tetap membuat klip melampaui max_dur, snap ke DALAM (start
    maju, end mundur); bila itu pula melanggar min_dur, batas asal dipertahankan.
    Deterministik, tanpa LLM.
    """
    if not clips or not word_segments:
        return clips
    import bisect
    bounds = _build_sentence_boundaries(word_segments)
    if not bounds:
        return clips

    snapped = 0
    for clip in clips:
        s, e = float(clip.get("start_time", 0.0)), float(clip.get("end_time", 0.0))
        if e - s < 5:
            continue

        # Snap keluar (memperluas): start mundur ke batas kalimat terdekat
        # di belakang, end maju ke batas terdekat di depan.
        i = bisect.bisect_right(bounds, s) - 1
        ns = bounds[i] if i >= 0 and s - bounds[i] <= SNAP_TOLERANCE else s
        j = bisect.bisect_left(bounds, e)
        ne = bounds[j] if j < len(bounds) and bounds[j] - e <= SNAP_TOLERANCE else e

        if not is_auto:
            # Preset durasi tetap: keluar tidak boleh melampaui max_dur.
            if ne - ns > max_dur + 0.5:
                m = bisect.bisect_left(bounds, s)
                ns2 = bounds[m] if m < len(bounds) and bounds[m] - s <= SNAP_TOLERANCE else s
                n = bisect.bisect_right(bounds, e) - 1
                ne2 = bounds[n] if n >= 0 and e - bounds[n] <= SNAP_TOLERANCE else e
                if ne2 - ns2 >= min_dur - 0.5:
                    ns, ne = ns2, ne2
                else:
                    ns, ne = s, e

        if ns != s or ne != e:
            snapped += 1
            clip["start_time"], clip["end_time"] = ns, ne
            logger.info(
                f"{log_prefix}Snap klip '{clip.get('title', '')}': "
                f"{s:.1f}-{e:.1f}s -> {ns:.1f}-{ne:.1f}s"
            )
    if snapped:
        logger.info(f"{log_prefix}Snap batas kalimat: {snapped} dari {len(clips)} klip digeser.")
    return clips


# ==========================================
# 6. GROQ CLOUD TRANSCRIPTION
# ==========================================
def extract_audio_for_stt(source_file: str, out_path: str) -> bool:
    """Ekstrak audio saja dari video: mono, 16kHz, bitrate kecil."""
    try:
        subprocess.run([
            "ffmpeg", "-y", "-i", source_file,
            "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "libmp3lame", "-b:a", f"{AUDIO_BITRATE_KBPS}k",
            out_path
        ], capture_output=True, check=True, timeout=120)
        return True
    except Exception as e:
        logger.error(f"Ekstraksi audio gagal: {e}")
        return False


def transcribe_with_groq(audio_path: str, job_id: str,
                         language: Optional[str] = None) -> Optional[str]:
    """Transkripsi via Groq Whisper API dengan retry + chunking untuk file besar.

    language: kode ISO ('id'/'en'/'ar'). None → auto-detect Whisper.
    """
    from groq import Groq

    # --- Cek durasi + ukuran file sebelum request ke Groq ---
    # Jika audio lebih panjang/dari dari batas, fallback ke Whisper lokal
    # agar tidak error 413 Payload Too Large
    max_sec = config['ai'].get('groq_max_audio_duration_sec', 300) or 0
    if max_sec > 0:
        dur_sec = get_video_duration(audio_path)
        logger.info(f"[{job_id}] Audio duration: {dur_sec or 0:.1f}s, max allowed: {max_sec}s")
        if dur_sec and dur_sec > max_sec:
            logger.info(f"[{job_id}] Audio > max duration for Groq ({dur_sec:.1f}s > {max_sec}s), fallback ke Whisper lokal")
            return None
    # Ukuran file juga bisa trigger 413 (Groq limit ~24MB)
    try:
        fsize_mb = os.path.getsize(audio_path) / (1024 * 1024)
        if fsize_mb > 20:
            logger.info(f"[{job_id}] File {fsize_mb:.1f}MB > 20MB, fallback ke Whisper lokal")
            return None
    except Exception:
        pass
    # -------------------------------------------------------

    from groq import Groq

    lang = language or GROQ_LANGUAGE or None
    GROQ_FILE_LIMIT = 24 * 1024 * 1024  # 24MB safe limit
    client = Groq(api_key=get_groq_key(), timeout=GROQ_TIMEOUT)

    def _transcribe_one(path: str, label: str) -> Optional[List[Tuple[float, float, str]]]:
        for attempt in range(1, GROQ_RETRIES + 1):
            try:
                with open(path, "rb") as f:
                    response = client.audio.transcriptions.create(
                        file=(os.path.basename(path), f.read()),
                        model=GROQ_MODEL,
                        language=lang,
                        response_format="verbose_json",
                    )
                segments = getattr(response, "segments", None)
                if not segments:
                    raise ValueError("Response tanpa segments")

                lines = []
                for seg in segments:
                    s = seg["start"] if isinstance(seg, dict) else seg.start
                    e = seg["end"] if isinstance(seg, dict) else seg.end
                    t = (seg["text"] if isinstance(seg, dict) else seg.text).strip()
                    lines.append((s, e, t))
                return lines

            except Exception as e:
                wait = min(OLLAMA_RETRY_BASE ** attempt, 20)
                logger.warning(f"[{job_id}] Groq {label} attempt {attempt}/{GROQ_RETRIES}: {e}")
                if attempt < GROQ_RETRIES:
                    time.sleep(wait)
        return None

    file_size = os.path.getsize(audio_path)

    if file_size <= GROQ_FILE_LIMIT:
        lines = _transcribe_one(audio_path, "(single)")
        if lines is None:
            return None
        return "\n".join(f"[{s:.2f}s - {e:.2f}s] {t}" for s, e, t in lines) + "\n"

    # File besar: pecah jadi beberapa bagian
    logger.info(f"[{job_id}] Audio {file_size/1024/1024:.1f}MB > limit, memecah...")
    bytes_per_sec = (AUDIO_BITRATE_KBPS * 1000) / 8
    seg_seconds = max(60, int((GROQ_FILE_LIMIT / bytes_per_sec) * 0.9))

    chunk_dir = Path(audio_path).parent / f"{Path(audio_path).stem}_chunks"
    chunk_dir.mkdir(exist_ok=True)

    try:
        subprocess.run([
            "ffmpeg", "-y", "-i", audio_path,
            "-f", "segment", "-segment_time", str(seg_seconds),
            "-c", "copy", "-reset_timestamps", "1",
            str(chunk_dir / "part_%03d.mp3")
        ], capture_output=True, check=True, timeout=300)
    except Exception as e:
        logger.error(f"[{job_id}] Gagal pecah audio: {e}")
        shutil.rmtree(chunk_dir, ignore_errors=True)
        return None

    chunk_files = sorted(chunk_dir.glob("part_*.mp3"))
    if not chunk_files:
        shutil.rmtree(chunk_dir, ignore_errors=True)
        return None

    all_lines = []
    offset = 0.0
    try:
        for idx, cf in enumerate(chunk_files):
            lines = _transcribe_one(str(cf), f"part {idx+1}/{len(chunk_files)}")
            if lines is None:
                return None
            for s, e, t in lines:
                all_lines.append(f"[{s + offset:.2f}s - {e + offset:.2f}s] {t}")
            dur = get_video_duration(str(cf))
            offset += dur if dur else seg_seconds
    finally:
        shutil.rmtree(chunk_dir, ignore_errors=True)

    return "\n".join(all_lines) + "\n"


# ==========================================
# 7. AI SCHEMA & PROMPTS
# ==========================================
class Clip(BaseModel):
    title: str = Field(description="Judul pendek menarik, maks 10 kata. Tulis semua istilah lengkap, DILARANG singkatan (mis. tulis 'Shallallahu Alaihi Wasallam', bukan 'SAW')")
    reason: str = Field(description="Alasan klip ini viral-worthy")
    score: int = Field(description="Skor viral 1-100")
    start_time: float = Field(description="Waktu mulai (detik)")
    end_time: float = Field(description="Waktu akhir (detik)")
    caption: str = Field(description="Caption medsos siap pakai (Bahasa Indonesia). Tulis semua istilah lengkap, DILARANG singkatan (mis. 'Subhanahu wa Ta'ala' bukan 'SWT', 'yang' bukan 'yg')")
    key_quote: Optional[str] = Field(
        default=None,
        description="1-2 kalimat kunci dari klip ini, dikutip VERBATIM (tepat seperti di transkrip) — inti pesan yang membuat klip ini penting. Kosong bila tidak ada.",
    )
    key_quote: Optional[str] = Field(
        None,
        description="1-2 kalimat paling penting dari klip ini, dikutip TEPAT (verbatim) dari transkrip. Ini inti pesan yang harus terlihat oleh penonton.",
    )


class VideoAnalysis(BaseModel):
    clips: List[Clip] = Field(description="List of viral clip moments")


@lru_cache(maxsize=16)
def get_schema_with_min_items(min_clips: int) -> dict:
    """JSON schema dengan minItems untuk Ollama constrained decoding."""
    schema = VideoAnalysis.model_json_schema()
    schema["properties"]["clips"]["minItems"] = min_clips
    return schema


VIRAL_CAPTION_RULES = """
ATURAN CAPTION (Instagram Reels/TikTok best practice):
- Baris pertama = hook kuat (pertanyaan/pernyataan mengejutkan)
- Body singkat 1-3 kalimat, pakai line break (\\n\\n)
- Total < 150 karakter sebelum hashtag
- Tutup 1 CTA singkat (misal: "Save biar gak lupa!")
- TEPAT 3-5 hashtag di baris terakhir (campur besar + niche)
- Maks 1-2 emoji

ATURAN PENULISAN (WAJIB, berlaku untuk title DAN caption):
- Tulis SEMUA istilah secara LENGKAP. DILARANG memakai singkatan.
- Honorifik Islam WAJIB ditulis penuh, JANGAN disingkat. Contoh:
  tulis "Shallallahu Alaihi Wasallam" (BUKAN "SAW"),
  "Subhanahu wa Ta'ala" (BUKAN "SWT"),
  "Radhiyallahu Anhu/Anha" (BUKAN "RA"),
  "Alaihissalam" (BUKAN "AS").
- Larangan ini juga mencakup singkatan umum lain (mis. "yg", "dgn", "tdk",
  "sdh", "utk"): tulis kata penuh ("yang", "dengan", "tidak", "sudah", "untuk").
- Nama gelar/institusi juga ditulis lengkap kecuali sudah lazim sebagai kata.
"""

CLIP_INTEGRITY_RULES = """
ATURAN KEUTUHAN KLIP (WAJIB, semua gaya konten):
- Klip harus UTUH dan bisa dipahami TANPA konteks sebelumnya.
- start_time harus di AWAL kalimat/pikiran yang lengkap, bukan di tengah
  kalimat. Jika momen penting butuh kalimat pembuka, masukkan kalimat itu.
- end_time harus di AKHIR kalimat yang lengkap, bukan di tengah kalimat.
- Penonton/pemirsa yang baru saja membuka klip harus langsung mengerti
  apa pesannya.
- Field "key_quote": 1-2 kalimat terpenting dari klip, dikutip TEPAT
  (verbatim) dari transkrip di atas — inilah inti pesan klip.
"""

PROMPT_TEMPLATES = {
    "dakwah": """
Anda ahli konten viral dakwah/kajian Islam.
Temukan {num_clips} momen paling menyentuh dan viral dari transkrip ini.

CIRI MOMEN VIRAL DAKWAH:
- Penjelasan menyentuh hati / membuat menangis
- Storytelling Nabi, Sahabat, kisah inspiratif
- Peringatan akhirat yang menggetarkan
- Nasihat sabar, syukur, taubat
- {duration_instruction}

Untuk setiap klip buat: title (maks 10 kata), caption (nada dakwah santun)
{viral_caption_rules}

WAJIB kembalikan TEPAT {num_clips} klip berbeda.
{integrity_rules}
Format JSON: {{"clips": [{{"title": "...", "reason": "...", "score": 95, "start_time": 125.5, "end_time": 180.0, "caption": "...", "key_quote": "..."}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
""",
    "podcast": """
Anda ahli konten viral podcast/interview.
Temukan {num_clips} momen paling engaging dari transkrip ini.

CIRI MOMEN VIRAL PODCAST (semua kategori sama validnya):
- Insight/penjelasan berharga yang padat
- Cerita personal menarik/lucu/mengejutkan
- Tips praktis langsung bisa dipakai
- Chemistry antar pembicara, banyolan asik
- Jawaban spontan/jujur/reflektif
- Debat hangat (kalau ada)
- Hook kuat yang bikin penasaran
- {duration_instruction}

Untuk setiap klip buat: title (maks 10 kata), caption
{viral_caption_rules}

WAJIB kembalikan TEPAT {num_clips} klip berbeda.
{integrity_rules}
Format JSON: {{"clips": [{{"title": "...", "reason": "...", "score": 92, "start_time": 125.5, "end_time": 180.0, "caption": "...", "key_quote": "..."}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
""",
    "general": """
Anda ahli konten viral TikTok/Reels.
Temukan {num_clips} momen terbaik dari transkrip ini.

CIRI MOMEN VIRAL:
- Hook kuat di awal (pertanyaan/provokasi)
- Emosi tinggi (marah, sedih, tertawa, terkejut)
- Informasi mengejutkan atau kontroversial
- {duration_instruction}

Untuk setiap klip buat: title (maks 10 kata), caption
{viral_caption_rules}

WAJIB kembalikan TEPAT {num_clips} klip berbeda.
{integrity_rules}
Format JSON: {{"clips": [{{"title": "...", "reason": "...", "score": 90, "start_time": 125.5, "end_time": 180.0, "caption": "...", "key_quote": "..."}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
"""
}

# ==========================================
# 8. GROQ TPM RATE LIMITER
# ==========================================
class _GroqRateLimiter:
    """Jaga akumulasi token tetap di bawah TPM limit (sliding window 60s)."""

    def __init__(self, tpm_limit: int, safety_margin: float):
        self.safe_limit = max(500, int(tpm_limit * safety_margin))
        self.window_seconds = 60.0
        self._usage: List[Tuple[float, int]] = []
        self._lock = threading.Lock()
        # Reservasi = prediksi, bukan tagihan akhir. Setelah respons Groq
        # datang, tagihan asli (usage) menggantikan prediksi supaya jendela
        # 60 detik tidak dipenuhi estimasi yang terlalu besar. Tanpa ini,
        # dua chunk paralel selalu saling menolak meski kuota masih ada.
        self._prediction_slots: Dict[int, int] = {}
        self._seq = 0

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        self._usage = [(t, tok) for t, tok in self._usage if t > cutoff]

    def acquire(self, estimated_tokens: int, label: str = "", max_wait: Optional[float] = None) -> int:
        """Pesan slot token; return id reservasi untuk `reconcile` nanti."""
        with self._lock:
            if estimated_tokens >= self.safe_limit:
                now = time.time()
                self._prune(now)
                self._usage.append((now, estimated_tokens))
                return -1

            while True:
                now = time.time()
                self._prune(now)
                current_usage = sum(tok for _, tok in self._usage)
                if current_usage + estimated_tokens <= self.safe_limit:
                    self._usage.append((now, estimated_tokens))
                    self._seq += 1
                    self._prediction_slots[self._seq] = len(self._usage) - 1
                    return self._seq
                oldest_time = self._usage[0][0] if self._usage else now
                sleep_for = max(0.5, self.window_seconds - (now - oldest_time) + 0.5)

                if max_wait is not None and sleep_for > max_wait:
                    raise TimeoutError(
                        f"Groq TPM penuh ({current_usage}/{self.safe_limit}), "
                        f"perlu tunggu ~{sleep_for:.0f}s > batas {max_wait:.0f}s"
                    )
                logger.info(f"[RateLimiter{(' ' + label) if label else ''}] "
                           f"TPM {current_usage}/{self.safe_limit}, tunggu {sleep_for:.1f}s...")
                time.sleep(min(sleep_for, self.window_seconds))

    def reconcile(self, reservation_id: int, actual_tokens: int) -> None:
        """Ganti prediksi dengan pemakaian asli dari respons Groq."""
        if reservation_id < 0:
            return
        with self._lock:
            idx = self._prediction_slots.pop(reservation_id, None)
            if idx is None or idx >= len(self._usage):
                return
            ts, _predicted = self._usage[idx]
            self._usage[idx] = (ts, max(0, int(actual_tokens)))


_groq_limiter = _GroqRateLimiter(GROQ_TPM_LIMIT, GROQ_TPM_SAFETY)


def _estimate_tokens(text: str) -> int:
    """Estimasi token untuk teks (default ~1.6 char/token, konservatif).

    Rasio ini dikalibrasi ulang dari `usage.prompt_tokens` Groq yang asli
    (lihat `_calibrate_tokens`), jadi estimasi makin akurat tiap job.
    """
    return int(len(text) / _CHARS_PER_TOKEN)


# Rasio char/token terukur (EMA). Mulai konservatif; Groq membalas
# prompt_tokens asli sehingga rasio bisa disesuaikan tanpa menebak.
_CHARS_PER_TOKEN = 1.6
_token_ratio_lock = threading.Lock()


def _calibrate_tokens(text_len: int, actual_prompt_tokens: int) -> None:
    """Perbarui rasio char/token dari pemakaian Groq yang sebenarnya."""
    global _CHARS_PER_TOKEN
    if text_len <= 0 or actual_prompt_tokens <= 0:
        return
    observed = text_len / actual_prompt_tokens
    # Batasi ke rentang wajar supaya satu respons aneh tidak merusak estimasi.
    observed = max(1.2, min(6.0, observed))
    with _token_ratio_lock:
        _CHARS_PER_TOKEN = _CHARS_PER_TOKEN * 0.8 + observed * 0.2


# ==========================================
# 9. SMART CHUNKING + MULTI-BACKEND ANALYSIS
# ==========================================
class SmartChunkProcessor:
    """Proses transkrip panjang dengan smart chunking + overlap."""

    def __init__(self, max_chars: int, overlap: int):
        self.max_chars = max_chars
        self.overlap = overlap

    def split_transcript(self, transcript: str) -> List[Dict]:
        """Bagi transkrip menjadi chunks dengan overlap."""
        lines = [l for l in transcript.split('\n') if l.strip()]
        chunks = []
        current_chunk = ""
        current_start = 0.0

        for line in lines:
            if not current_chunk:
                current_start = self._parse_timestamp(line, current_start)

            if len(current_chunk) + len(line) < self.max_chars:
                current_chunk += line + "\n"
            else:
                if current_chunk:
                    chunks.append({"text": current_chunk.strip(), "start_time": current_start})
                overlap_lines = current_chunk.split('\n')[-10:]
                current_chunk = '\n'.join(overlap_lines) + "\n" + line + "\n"
                current_start = self._parse_timestamp(
                    overlap_lines[0] if overlap_lines else "", current_start
                )

        if current_chunk.strip():
            chunks.append({"text": current_chunk.strip(), "start_time": current_start})
        return chunks

    @staticmethod
    def _parse_timestamp(line: str, fallback: float) -> float:
        try:
            ts_part = line.split(']')[0].replace('[', '')
            raw = ts_part.split(' - ')[0].strip()
            raw = raw[:-1] if raw.endswith('s') else raw
            return float(raw)
        except Exception:
            return fallback

    # --- BACKEND: GROQ ---
    def analyze_chunk_groq(self, chunk: Dict, chunk_num: int, total_chunks: int,
                           num_clips: int, prompt_style: str, duration_instruction: str) -> List[Dict]:
        """Analisis via Groq LLM (JSON mode)."""
        from groq import Groq

        prompt = self._build_prompt(chunk, chunk_num, total_chunks, num_clips, prompt_style, duration_instruction)
        prompt += "\n\nPENTING: Jawab HANYA dengan JSON valid sesuai format di atas."

        client = Groq(api_key=get_groq_key(), timeout=GROQ_TIMEOUT)
        # Kalibrasi: output nyata per klip (title+caption+reason+skor+waktu)
        # ~300-350 token, bukan 700. Over-estimate lama bikin rate limiter Groq
        # (TPM 12k) me-reserve kuota berlebih → lebih lambat & boros tanpa guna.
        max_tokens = min(8192, 512 + 350 * num_clips)
        # gpt-oss adalah model reasoning: ia menghabiskan token untuk "berpikir"
        # sebelum menulis JSON. Tanpa effort rendah + budget ekstra, JSON sering
        # terpotong ("max completion tokens reached before generating a valid
        # document"). Model non-reasoning (mis. llama) tidak menerima param ini.
        is_reasoning = "gpt-oss" in GROQ_LLM_MODEL.lower()
        if is_reasoning:
            max_tokens = min(8192, max_tokens + 1500)
        extra = {"reasoning_effort": "low"} if is_reasoning else {}
        # Reservasi = prediksi output, BUKAN plafon `max_tokens`. Output nyata
        # ~300-350 token/klip; memesan plafon penuh membuat dua chunk paralel
        # selalu menolak satu sama lain di TPM 12k.
        reserve_out = min(max_tokens, 400 + 400 * num_clips)

        last_error: Optional[Exception] = None
        for attempt in range(1, GROQ_RETRIES + 1):
            try:
                estimated = _estimate_tokens(prompt) + reserve_out
                reservation = _groq_limiter.acquire(
                    estimated, f"chunk {chunk_num}/{total_chunks}", max_wait=GROQ_MAX_WAIT
                )

                response = client.chat.completions.create(
                    model=GROQ_LLM_MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=TEMPERATURE,
                    max_tokens=max_tokens,
                    response_format={"type": "json_object"},
                    **extra,
                )
                # Ganti prediksi dengan tagihan asli + kalibrasi rasio token.
                usage = getattr(response, "usage", None)
                if usage is not None:
                    prompt_tok = getattr(usage, "prompt_tokens", 0) or 0
                    completion_tok = getattr(usage, "completion_tokens", 0) or 0
                    _groq_limiter.reconcile(reservation, prompt_tok + completion_tok)
                    _calibrate_tokens(len(prompt), prompt_tok)
                    logger.info(
                        f"[Groq] Chunk {chunk_num} usage: prompt {prompt_tok}, "
                        f"completion {completion_tok}, total {prompt_tok + completion_tok} "
                        f"(estimasi {estimated})"
                    )
                else:
                    _groq_limiter.reconcile(reservation, estimated)

                content = response.choices[0].message.content
                if not content:
                    raise ValueError("Response kosong")

                return self._parse_and_offset(content, chunk)

            except Exception as e:
                last_error = e
                should_retry, wait = self._parse_groq_error(e)
                logger.warning(f"[Groq] Chunk {chunk_num} attempt {attempt}: {e}")
                if not should_retry:
                    break
                if attempt < GROQ_RETRIES:
                    time.sleep(wait)

        raise RuntimeError(f"Groq gagal: {last_error}")

    # --- BACKEND: OLLAMA ---
    def analyze_chunk_ollama(self, chunk: Dict, chunk_num: int, total_chunks: int,
                             num_clips: int, prompt_style: str, duration_instruction: str) -> List[Dict]:
        """Analisis via Ollama (lokal, unlimited)."""
        prompt = self._build_prompt(chunk, chunk_num, total_chunks, num_clips, prompt_style, duration_instruction)

        last_error: Optional[Exception] = None
        for attempt in range(1, OLLAMA_RETRIES + 1):
            try:
                # Ollama lokal — tak ada kuota TPM, jadi output JANGAN dibatasi
                # ketat. Cap terlalu kecil bikin JSON terpotong (EOF while parsing).
                # Beri headroom lega; kalibrasi hemat token hanya relevan utk cloud.
                dynamic_predict = 1024 + (700 * num_clips)
                # Timeout eksplisit: default ollama.chat = tanpa batas, jadi model
                # yang macet/kehabisan memori bisa menggantung job selamanya.
                response = ollama.Client(timeout=OLLAMA_TIMEOUT).chat(
                    model=OLLAMA_MODEL,
                    messages=[{'role': 'user', 'content': prompt}],
                    format=get_schema_with_min_items(num_clips),
                    options={"temperature": TEMPERATURE, "num_ctx": 8192, "num_predict": dynamic_predict}
                )
                return self._parse_and_offset(response['message']['content'], chunk)

            except Exception as e:
                last_error = e
                wait = min(OLLAMA_RETRY_BASE ** attempt, 20)
                logger.warning(f"[Ollama] Chunk {chunk_num} attempt {attempt}: {e}")
                if attempt < OLLAMA_RETRIES:
                    time.sleep(wait)

        raise RuntimeError(f"Ollama gagal: {last_error}")

    # --- HELPERS ---
    def _build_prompt(self, chunk, chunk_num, total_chunks, num_clips, prompt_style, duration_instruction) -> str:
        template = PROMPT_TEMPLATES.get(prompt_style, PROMPT_TEMPLATES["general"])
        return template.format(
            num_clips=num_clips,
            chunk_num=chunk_num,
            total_chunks=total_chunks,
            transcript=chunk['text'],
            duration_instruction=duration_instruction,
            viral_caption_rules=VIRAL_CAPTION_RULES,
            integrity_rules=CLIP_INTEGRITY_RULES,
        )

    def _parse_and_offset(self, content: str, chunk: Dict) -> List[Dict]:
        """Parse JSON response dan offset timestamps."""
        analysis = VideoAnalysis.model_validate_json(content)
        clips = [clip.model_dump() for clip in analysis.clips]
        for clip in clips:
            clip['start_time'] += chunk['start_time']
            clip['end_time'] += chunk['start_time']
        return clips

    @staticmethod
    def _parse_groq_error(e: Exception) -> Tuple[bool, float]:
        """Determine retry strategy untuk Groq errors."""
        msg = str(e).lower()
        if isinstance(e, TimeoutError) or "budget penuh" in msg:
            return False, 0
        if "decommission" in msg or "model_not_found" in msg or "404" in msg:
            return False, 0
        if "request too large" in msg or "reduce your message" in msg:
            return False, 0
        m = re.search(r"try again in (\d+(?:\.\d+)?)s", str(e), re.IGNORECASE)
        if m:
            return True, float(m.group(1)) + 1
        return True, 2


# ==========================================
# 10. FALLBACK CHAIN & PARALLEL ANALYSIS
# ==========================================
BACKEND_LABELS = {"groq": "Groq", "ollama": "Ollama (lokal)"}


def _llm_fallback_order() -> List[str]:
    """Buat urutan fallback: backend utama → ollama.

    Rantai sengaja hanya Groq (cloud, cepat selama kuota TPM ada) → Ollama
    (lokal, unlimited, jaring pengaman). OpenRouter/Gemini dikeluarkan.
    """
    order = [get_backend("llm")]
    if get_groq_key() and "groq" not in order:
        order.append("groq")
    if "ollama" not in order:
        order.append("ollama")
    return order


def analyze_chunks_parallel(chunk_processor: SmartChunkProcessor, chunks: List[Dict],
                             profile: dict, num_clips_target: int, duration_instruction: str,
                             progress_cb=None) -> List[Dict]:
    """Analisis semua chunk secara paralel dengan fallback chain per chunk."""
    all_clips: List[Dict] = []
    total = len(chunks)
    completed = 0
    lock = threading.Lock()
    backend_order = _llm_fallback_order()

    fn_map = {
        "groq": chunk_processor.analyze_chunk_groq,
        "ollama": chunk_processor.analyze_chunk_ollama,
    }
    chain = [(name, fn_map[name]) for name in backend_order if name in fn_map]
    logger.info(f"LLM fallback chain: {' → '.join(BACKEND_LABELS.get(n, n) for n, _ in chain)}")

    # Oversampling per chunk untuk buffer dedup/filter
    clips_per_chunk = max(
        profile['clips_per_chunk'],
        math.ceil((num_clips_target * 1.6) / max(total, 1))
    )
    clips_per_chunk = min(clips_per_chunk, 8)

    def _run(i: int, chunk: Dict) -> List[Dict]:
        for name, analyze_fn in chain:
            try:
                return analyze_fn(
                    chunk=chunk, chunk_num=i + 1, total_chunks=total,
                    num_clips=clips_per_chunk, prompt_style=profile['prompt_style'],
                    duration_instruction=duration_instruction,
                )
            except Exception as e:
                is_last = (name, analyze_fn) == chain[-1]
                logger.warning(
                    f"Chunk {i+1}/{total}: {BACKEND_LABELS.get(name, name)} gagal ({e})"
                    f"{'' if is_last else ' → coba backend berikutnya...'}"
                )
                continue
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


def select_best_clips(all_clips: List[Dict], num_clips: int,
                       min_duration: int = 20, max_duration: int = 180) -> List[Dict]:
    """Sort by score, hapus duplikat overlap, filter durasi."""
    all_clips.sort(key=lambda x: x.get('score', 0), reverse=True)

    # Filter skor viral dari Settings (clips.min_viral_score); 0 = tanpa filter.
    min_score = float(get_cfg('clips.min_viral_score', 0))

    unique: List[Dict] = []
    for clip in all_clips:
        is_dup = False
        for existing in unique:
            overlap_start = max(clip['start_time'], existing['start_time'])
            overlap_end = min(clip['end_time'], existing['end_time'])
            clip_dur = clip['end_time'] - clip['start_time']
            if clip_dur > 0 and (overlap_end - overlap_start) / clip_dur > 0.5:
                is_dup = True
                break
        if not is_dup:
            unique.append(clip)

    final = [c for c in unique[:num_clips]
             if c.get('score', 0) >= min_score
             and min_duration <= (c['end_time'] - c['start_time']) <= max_duration]

    # Fallback: ambil klip tambahan jika kurang
    if len(final) < num_clips:
        for clip in unique:
            if len(final) >= num_clips:
                break
            if clip in final:
                continue
            if clip.get('score', 0) < min_score:
                continue
            dur = clip['end_time'] - clip['start_time']
            if dur < min_duration:
                clip = dict(clip)
                clip['end_time'] = clip['start_time'] + min_duration + 10
            elif dur > max_duration:
                clip = dict(clip)
                clip['end_time'] = clip['start_time'] + max_duration - 1
            final.append(clip)

    return final


# ==========================================
# 11. TRANSCRIPT CACHE
# ==========================================
def _cache_key(url_or_file: str) -> str:
    """Hash key untuk cache transkrip."""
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


def load_cached_transcript(key: str) -> Optional[str]:
    if not CACHE_TRANSCRIPTS:
        return None
    cache_file = CACHE_DIR / f"{key}.txt"
    if cache_file.exists():
        logger.info(f"Cache HIT: {key}")
        return cache_file.read_text(encoding='utf-8')
    return None


def save_cached_transcript(key: str, transcript: str) -> None:
    if CACHE_TRANSCRIPTS:
        (CACHE_DIR / f"{key}.txt").write_text(transcript, encoding='utf-8')


# ==========================================
# 12. CLEANUP (background)
# ==========================================
def _cleanup_old_jobs() -> None:
    cutoff = time.time() - CACHE_MAX_AGE_HOURS * 3600
    for job_dir in JOBS_DIR.iterdir():
        if not job_dir.is_dir():
            continue
        try:
            # Project yang ditandai "Simpan Project" (saved=true di meta.json)
            # TIDAK boleh dihapus, meski umurnya melewati ambang. Tanpa ini,
            # fitur simpan project tak ada artinya karena folder tetap disapu.
            meta_file = job_dir / "meta.json"
            if meta_file.is_file():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    if meta.get("saved"):
                        continue
                except Exception:
                    pass  # meta rusak → perlakukan sebagai belum disave
            if job_dir.stat().st_mtime < cutoff:
                shutil.rmtree(job_dir, ignore_errors=True)
                logger.info(f"Cleanup: {job_dir.name}")
        except Exception:
            pass


def _cleanup_loop():
    while True:
        time.sleep(3600)
        _cleanup_old_jobs()


threading.Thread(target=_cleanup_loop, daemon=True, name="cleanup").start()


# ==========================================
# 13. MAIN PROCESSING PIPELINE
# ==========================================
def process_clip_pipeline(url_or_file: str, duration_mode: str, content_type: str,
                           aspect_ratio: str, speaker_mode: str = "single",
                           language: Optional[str] = None,
                           progress=gr.Progress(),
                           job_id: Optional[str] = None) -> Tuple[str, List[Dict]]:
    """Main pipeline: download → transcribe → analyze → cut → track → output.

    speaker_mode: "single" (kamera ikut active speaker), "split" (paksa split-
    screen multispeaker), atau "auto" (deteksi jumlah wajah per klip).
    language: kode bahasa transkrip 'id'/'en'/'ar' (None → default config)."""

    if not url_or_file:
        return "❌ Masukkan YouTube URL atau upload video file.", []

    # Parse duration & aspect ratio
    dur_preset = DURATION_PRESETS.get(duration_mode, DURATION_PRESETS[DEFAULT_DURATION_PRESET])
    min_dur, max_dur = dur_preset if dur_preset else (20, 180)
    is_auto = dur_preset is None
    duration_instruction = (
        "Durasi tiap klip TIDAK harus seragam - pilih durasi paling pas (20-180 detik)."
        if is_auto else f"Durasi tiap klip WAJIB antara {min_dur}-{max_dur} detik."
    )
    target_w, target_h = ASPECT_RATIOS.get(aspect_ratio, ASPECT_RATIOS[DEFAULT_ASPECT_RATIO])

    # Bahasa transkrip: validasi ke set yang didukung, fallback ke config.
    stt_language = (language or "").lower().strip()
    if stt_language not in ("id", "en", "ar"):
        stt_language = GROQ_LANGUAGE or "id"

    # Acquire job semaphore. Job API sudah memegang slotnya lebih dulu (supaya
    # job yang macet bisa dicabut watchdog), jadi kalau `job_id` diberikan
    # slot tidak diambil lagi di sini.
    slot_owner = None if job_id else f"pipeline-{uuid.uuid4().hex[:8]}"
    if slot_owner is not None and not _job_slot.acquire(slot_owner, timeout=1):
        return f"⏳ Server sedang memproses job lain. Coba lagi sebentar.", []

    # Nama folder pakai id internal; log sebaiknya pakai job_id API (dari
    # pemanggil) supaya bisa dikorelasikan dengan job di UI/API.
    folder_id = uuid.uuid4().hex[:8]
    job_name = f"{time.strftime('%Y%m%d_%H%M')}_{content_type}_{folder_id}"
    job_dir = JOBS_DIR / job_name
    job_dir.mkdir(parents=True, exist_ok=True)
    job_id = job_id or folder_id
    logger.info(f"=== JOB {job_id} START ({content_type}, {duration_mode}, {aspect_ratio}) ===")

    try:
        profile = CONTENT_PROFILES.get(content_type, CONTENT_PROFILES["Lainnya"])

        # --- STAGE 1: DOWNLOAD / RESOLVE SOURCE ---
        progress(0.05, desc="📥 Menyiapkan video sumber...")
        source_file = None
        cache_key_str = None
        is_url = isinstance(url_or_file, str) and url_or_file.startswith("http")

        if is_url:
            cache_key_str = f"{_cache_key(url_or_file)}_{get_backend('stt')}_{stt_language}"
            source_file = str(job_dir / "source.mp4")
            base_opts = {
                'format': 'bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b',
                'merge_output_format': 'mp4',
                'outtmpl': source_file,
                'quiet': True,
                'no_warnings': True,
                'no_playlist': True,
                'concurrent_fragment_downloads': 4,
                # Batas waktu jaringan: tanpa ini yt-dlp bisa menggantung
                # selamanya pada koneksi putus di tengah unduhan.
                'socket_timeout': 30,
                'retries': 3,
            }
            # YouTube makin agresif memblokir unduhan "polos" (HTTP 403 / bot-check).
            # Coba berurutan, berhenti di percobaan pertama yang berhasil:
            #   1) cookies Edge  → tampil sebagai user login (paling andal)
            #   2) client alternatif (android/ios) → kadang lolos tanpa cookies
            #   3) polos          → perilaku lama sebagai upaya terakhir
            attempts = [
                {"cookiesfrombrowser": ("edge",)},
                {"extractor_args": {"youtube": {"player_client": ["android", "ios"]}}},
                {},
            ]
            last_err: Optional[Exception] = None
            downloaded = False
            for n, extra in enumerate(attempts, 1):
                opts = {**base_opts, **extra}
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        ydl.download([url_or_file])
                    downloaded = True
                    logger.info(f"[{job_id}] Download OK (percobaan {n})")
                    break
                except Exception as e:
                    last_err = e
                    logger.warning(f"[{job_id}] Download percobaan {n} gagal: {e}")
                    # File parsial dari percobaan gagal jangan bikin percobaan
                    # berikutnya salah kira sudah terunduh.
                    if os.path.exists(source_file):
                        try:
                            os.remove(source_file)
                        except OSError:
                            pass
            if not downloaded:
                logger.error(f"[{job_id}] Semua percobaan download gagal: {last_err}")
                return (
                    f"❌ Gagal download video: {last_err}. "
                    "Coba video lain atau upload file langsung.",
                    [],
                )
        else:
            src_path = url_or_file.name if hasattr(url_or_file, 'name') else str(url_or_file)
            cache_key_str = f"{_cache_key(src_path)}_{get_backend('stt')}_{stt_language}"
            source_file = src_path

        if not source_file or not os.path.exists(source_file):
            return "❌ File sumber tidak ditemukan!", []

        # Validasi durasi
        duration = get_video_duration(source_file)
        if duration and duration > MAX_VIDEO_MINUTES * 60:
            return f"❌ Video terlalu panjang ({duration/60:.1f} menit, maks {MAX_VIDEO_MINUTES}).", []

        num_clips = estimate_num_clips(duration, min_dur, max_dur)
        logger.info(f"[{job_id}] Video {duration or 0:.0f}s → target {num_clips} klip")

        # --- STAGE 2: TRANSCRIPTION (YouTube sub → Groq → Whisper lokal) ---
        progress(0.10, desc="🎙️ Transkripsi audio...")

        segment_transcript = load_cached_transcript(cache_key_str) if cache_key_str else None

        if segment_transcript is None:
            # 1) Whisper LOKAL — jalur utama saat ini (stt_backend: "whisper").
            #    Bahasa yang dipilih user diteruskan supaya Whisper tidak salah
            #    mendeteksi (penting untuk 'ar' & campuran ID/EN).
            if get_backend("stt") == "whisper":
                progress(0.15, desc="🖥️ Transkripsi via Whisper lokal...")
                try:
                    segment_transcript = transcribe_local(source_file, stt_language)
                except Exception as e:
                    return f"❌ Transkripsi lokal gagal: {e}", []

            # 2) YouTube subtitle (opsional, hanya bila try_youtube_subs_first).
            if segment_transcript is None and TRY_YOUTUBE_SUBS and is_url:
                progress(0.12, desc="📝 Mencoba YouTube subtitle...")
                segment_transcript = try_youtube_subtitles(url_or_file, job_dir, stt_language)

            # 3) Groq Whisper (cloud) — fallback bila backend groq / lokal gagal.
            if segment_transcript is None and get_backend("stt") == "groq":
                progress(0.15, desc="🎧 Mengekstrak audio...")
                audio_path = str(job_dir / "audio_extract.mp3")
                if not extract_audio_for_stt(source_file, audio_path):
                    return "❌ Gagal mengekstrak audio.", []

                progress(0.20, desc="☁️ Transkripsi via Groq Whisper...")
                try:
                    segment_transcript = transcribe_with_groq(audio_path, job_id, stt_language)
                finally:
                    if os.path.exists(audio_path):
                        os.remove(audio_path)

                if segment_transcript is None:
                    # Fallback ke Whisper lokal (misal audio terlalu lama buat Groq,
                    # atau error 413 Payload Too Large)
                    if get_backend("stt") == "groq":
                        progress(0.15, desc="🖥️ Transkripsi via Whisper lokal (batas durasi Groq)...")
                        try:
                            segment_transcript = transcribe_local(source_file, stt_language)
                        except Exception as e:
                            logger.warning(f"[{job_id}] Whisper lokal juga gagal: {e}")
                            segment_transcript = None
                    if segment_transcript is None:
                        return "❌ Transkripsi Groq gagal. Cek log untuk detail.", []

            # 4) Whisper lokal sebagai jaring pengaman terakhir (backend groq).
            if segment_transcript is None and get_backend("stt") != "whisper":
                progress(0.15, desc="🖥️ Transkripsi via Whisper lokal...")
                ensure_whisper_model()
                try:
                    segment_transcript = transcribe_local(source_file, stt_language)
                except Exception as e:
                    return f"❌ Transkripsi lokal gagal: {e}", []

            if not segment_transcript:
                return "❌ Semua metode transkripsi gagal.", []

            logger.info(f"[{job_id}] Transkripsi: {len(segment_transcript)} karakter")
            if cache_key_str:
                save_cached_transcript(cache_key_str, segment_transcript)
        else:
            progress(0.24, desc="⚡ Memakai transkrip dari cache...")

        (job_dir / "full_transcript.txt").write_text(segment_transcript, encoding='utf-8')
        progress(0.25, desc=f"🧠 AI menganalisis ({content_type} mode)...")

        # --- STAGE 3: AI ANALYSIS ---
        chunk_processor = SmartChunkProcessor(
            max_chars=min(profile['chunk_size'], GROQ_MAX_CHARS),
            overlap=min(profile['overlap'], GROQ_MAX_CHARS // 4)
        )

        # Single-call jika transkrip cukup pendek
        all_clips_data: Optional[List[Dict]] = None
        backend_order = _llm_fallback_order()

        if len(segment_transcript) <= GROQ_MAX_CHARS:
            primary = backend_order[0]
            fn_map = {
                "groq": chunk_processor.analyze_chunk_groq,
                "ollama": chunk_processor.analyze_chunk_ollama,
            }
            if primary in fn_map:
                single_clips = min(math.ceil(num_clips * 1.3), MAX_CLIPS_AUTO + 10)
                try:
                    progress(0.35, desc=f"🧠 {BACKEND_LABELS.get(primary, primary)} menganalisis...")
                    all_clips_data = fn_map[primary](
                        chunk={"text": segment_transcript, "start_time": 0.0},
                        chunk_num=1, total_chunks=1,
                        num_clips=single_clips,
                        prompt_style=profile['prompt_style'],
                        duration_instruction=duration_instruction,
                    )
                    progress(0.65, desc="✅ Analisis selesai")
                except Exception as e:
                    logger.warning(f"[{job_id}] Single-call gagal ({e}) → chunked mode")
                    all_clips_data = None

        # Chunked mode (transkrip panjang atau single-call gagal)
        if all_clips_data is None:
            chunks = chunk_processor.split_transcript(segment_transcript)
            logger.info(f"[{job_id}] {len(chunks)} chunks (paralel {MAX_PARALLEL_CHUNKS})")

            def _progress(done, total):
                progress(0.25 + 0.40 * (done / max(total, 1)),
                          desc=f"Menganalisis chunk {done}/{total}...")

            all_clips_data = analyze_chunks_parallel(
                chunk_processor, chunks, profile, num_clips, duration_instruction, _progress
            )

        gc.collect()

        # --- STAGE 4: SELECT BEST CLIPS ---
        logger.info(f"[{job_id}] Total kandidat: {len(all_clips_data)}")
        final_clips = select_best_clips(all_clips_data, num_clips, min_dur, max_dur)

        # Clamp timestamps ke durasi video
        if duration:
            clamped = []
            for clip in final_clips:
                clip = dict(clip)
                clip['start_time'] = max(0.0, min(clip['start_time'], duration))
                clip['end_time'] = max(0.0, min(clip['end_time'], duration))
                if clip['end_time'] - clip['start_time'] >= 5:
                    clamped.append(clip)
            final_clips = clamped

        if not final_clips:
            return "⚠️ Tidak ada momen viral yang valid ditemukan.", []

        # --- STAGE 5: CUTTING + FACE TRACKING ---
        progress(0.65, desc="✂️ Memotong klip...")
        encoder = get_video_encoder()
        raw_paths: Dict[int, str] = {}

        def _cut_clip(i: int, clip: Dict) -> Tuple[int, Optional[str]]:
            start, end = clip["start_time"], clip["end_time"]
            raw_path = str(job_dir / f"raw_clip_{i}.mp4")
            for attempt in range(1, 3):
                try:
                    subprocess.run([
                        "ffmpeg", "-y", "-ss", str(start), "-i", source_file,
                        "-to", str(end - start),
                        "-c:v", encoder, "-preset", "fast" if encoder == "libx264" else "p4",
                        "-c:a", "aac", raw_path
                    ], capture_output=True, check=True, timeout=300)
                    return i, raw_path
                except Exception as e:
                    logger.warning(f"[{job_id}] Cut clip {i+1} attempt {attempt}: {e}")
                    time.sleep(1)
            return i, None

        with ThreadPoolExecutor(max_workers=CUT_WORKERS, thread_name_prefix="cut") as executor:
            futures = [executor.submit(_cut_clip, i, c) for i, c in enumerate(final_clips)]
            for future in as_completed(futures):
                i, path = future.result()
                if path:
                    raw_paths[i] = path

        # Face tracking + crop
        progress(0.80, desc="🎬 Face tracking & crop...")
        final_results: List[Dict] = []

        try:
            from active_speaker import render_clip
        except ImportError as e:
            return f"❌ Modul active_speaker tidak tersedia: {e}", []

        for i, clip in enumerate(final_clips):
            if i not in raw_paths:
                continue

            raw_path = raw_paths[i]
            score = clip.get('score', 0)
            final_path = str(job_dir / f"clip_{i+1:02d}_score{score}.mp4")
            progress(0.80 + 0.18 * (i / max(len(final_clips), 1)),
                      desc=f"Tracking clip {i+1}/{len(final_clips)}...")

            try:
                success = False
                for t_attempt in range(1, 3):
                    success = render_clip(
                        raw_path, final_path,
                        mode=speaker_mode,
                        face_interval=profile['face_interval'],
                        smoothing=profile['smoothing'],
                        target_w=target_w,
                        target_h=target_h,
                    )
                    if success and os.path.exists(final_path):
                        break
                    time.sleep(1)

                if success and os.path.exists(final_path):
                    final_results.append({
                        "path": final_path,
                        "title": clip.get("title", f"Klip {i+1}"),
                        "score": score,
                        "reason": clip.get("reason", ""),
                        "caption": clip.get("caption", ""),
                        # Metadata untuk editor per-klip (trim + recut/re-layout).
                        "start_time": clip.get("start_time"),
                        "end_time": clip.get("end_time"),
                        "speaker_mode": speaker_mode,
                    })
            except Exception as e:
                logger.warning(f"[{job_id}] Clip {i+1} tracking error: {e}")
            finally:
                if os.path.exists(raw_path):
                    os.remove(raw_path)

        progress(1.0, desc="✅ Selesai!")

        if not final_results:
            return "⚠️ Semua klip gagal di-render. Cek log untuk detail.", []

        # Simpan results ke file (fix halaman Hasil)
        _save_results_to_file(final_results)

        msg = f"✅ {len(final_results)} klip viral berhasil ({content_type}, {aspect_ratio}) - Job: {job_id}"
        if len(final_results) < num_clips:
            msg += f" (dari {num_clips} target)"
        logger.info(f"[{job_id}] {msg}")
        return msg, final_results

    except Exception as e:
        logger.exception(f"[{job_id}] Pipeline error")
        return f"❌ Error: {e}", []

    finally:
        # Sumber job URL (source.mp4 di job_dir) sengaja DIPERTAHANKAN agar klip
        # bisa di-recut/re-layout per klip lewat editor. Cleanup umur job
        # (_cleanup_old_jobs / backend _cleanup_unsaved) yang akan menghapusnya
        # bersama seluruh folder job. File upload sementara di luar job_dir tidak
        # kita sentuh di sini (dikelola pemanggil).
        if slot_owner is not None:
            _job_slot.release(slot_owner)
        logger.info(f"=== JOB {job_id} END ===")


# ==========================================
# 13b. AUDIO PROCESSING PIPELINE (Audio Mode)
# ==========================================
def process_audio_pipeline(url_or_file: str, duration_mode: str, content_type: str,
                           language: Optional[str] = None,
                           progress=gr.Progress(),
                           job_id: Optional[str] = None) -> Tuple[str, Dict]:
    """Audio-only pipeline: download → clean audio → transcribe → analyze → output.
    
    Outputs:
    - master_audio.mp3: Full clear audio (cleaned, normalized, filler removed)
    - full_transcript.txt: Full transcript with timestamps
    - auto_clips/: Individual audio clips with their own transcripts
    
    language: kode bahasa transkrip 'id'/'en'/'ar' (None → default config)."""
    
    if not url_or_file:
        return "❌ Masukkan YouTube URL atau upload audio/video file.", {}
    
    # Parse duration
    dur_preset = DURATION_PRESETS.get(duration_mode, DURATION_PRESETS[DEFAULT_DURATION_PRESET])
    min_dur, max_dur = dur_preset if dur_preset else (20, 180)
    is_auto = dur_preset is None
    duration_instruction = (
        "Durasi tiap klip TIDAK harus seragam - pilih durasi paling pas (20-180 detik)."
        if is_auto else f"Durasi tiap klip WAJIB antara {min_dur}-{max_dur} detik."
    )
    
    # Bahasa transkrip
    stt_language = (language or "").lower().strip()
    if stt_language not in ("id", "en", "ar"):
        stt_language = GROQ_LANGUAGE or "id"
    
    # Acquire job semaphore
    slot_owner = None if job_id else f"audio-pipeline-{uuid.uuid4().hex[:8]}"
    if slot_owner is not None and not _job_slot.acquire(slot_owner, timeout=1):
        return f"⏳ Server sedang memproses job lain. Coba lagi sebentar.", {}
    
    # Nama folder
    folder_id = uuid.uuid4().hex[:8]
    job_name = f"{time.strftime('%Y%m%d_%H%M')}_audio_{content_type}_{folder_id}"
    job_dir = JOBS_DIR / job_name
    job_dir.mkdir(parents=True, exist_ok=True)
    job_id = job_id or folder_id
    logger.info(f"=== AUDIO JOB {job_id} START ({content_type}, {duration_mode}) ===")
    
    try:
        profile = CONTENT_PROFILES.get(content_type, CONTENT_PROFILES["Lainnya"])
        
        # --- STAGE 1: DOWNLOAD / RESOLVE SOURCE ---
        progress(0.05, desc="📥 Menyiapkan sumber audio...")
        source_file = None
        cache_key_str = None
        is_url = isinstance(url_or_file, str) and url_or_file.startswith("http")
        
        if is_url:
            cache_key_str = f"{_cache_key(url_or_file)}_audio_{get_backend('stt')}_{stt_language}"
            source_file = str(job_dir / "source.mp4")  # Download video, extract audio later
            base_opts = {
                'format': 'bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b',
                'merge_output_format': 'mp4',
                'outtmpl': source_file,
                'quiet': True,
                'no_warnings': True,
                'no_playlist': True,
                'concurrent_fragment_downloads': 4,
                'socket_timeout': 30,
                'retries': 3,
            }
            attempts = [
                {"cookiesfrombrowser": ("edge",)},
                {"extractor_args": {"youtube": {"player_client": ["android", "ios"]}}},
                {},
            ]
            last_err: Optional[Exception] = None
            downloaded = False
            for n, extra in enumerate(attempts, 1):
                opts = {**base_opts, **extra}
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        ydl.download([url_or_file])
                    downloaded = True
                    logger.info(f"[{job_id}] Download OK (percobaan {n})")
                    break
                except Exception as e:
                    last_err = e
                    logger.warning(f"[{job_id}] Download percobaan {n} gagal: {e}")
                    if os.path.exists(source_file):
                        try:
                            os.remove(source_file)
                        except OSError:
                            pass
            if not downloaded:
                logger.error(f"[{job_id}] Semua percobaan download gagal: {last_err}")
                return f"❌ Gagal download: {last_err}", {}
        else:
            src_path = url_or_file.name if hasattr(url_or_file, 'name') else str(url_or_file)
            cache_key_str = f"{_cache_key(src_path)}_audio_{get_backend('stt')}_{stt_language}"
            source_file = src_path
        
        if not source_file or not os.path.exists(source_file):
            return "❌ File sumber tidak ditemukan!", {}
        
        # Validasi durasi
        duration = get_video_duration(source_file)
        if duration and duration > MAX_VIDEO_MINUTES * 60:
            return f"❌ Audio terlalu panjang ({duration/60:.1f} menit, maks {MAX_VIDEO_MINUTES}).", {}
        
        # Estimasi total proses (informasi untuk user). Faktor kasar per
        # backend STT × durasi audio + ~4 mnt untuk cleaning/analisis/kliping.
        # shortcut: faktor statis; kalibrasi ulang bila sering meleset.
        if duration:
            _stt = get_backend("stt")
            _f = {"groq": 0.2, "whisper": 1.8 if WHISPER_CPU_FALLBACK else 0.4}.get(_stt, 1.0)
            _lbl = _stt
            # Mirror transcribe_audio_full: groq + audio > limit → jalan pakai
            # Whisper lokal, jadi estimasi juga harus pakai faktor whisper.
            if _stt == "groq":
                _max_g = config['ai'].get('groq_max_audio_duration_sec', 300) or 0
                if _max_g > 0 and duration > _max_g:
                    _f = 1.8 if WHISPER_CPU_FALLBACK else 0.4
                    _lbl = "whisper (groq fallback)"
            _est_mnt = (duration * _f + 240) / 60
            progress(0.08, desc=f"⏱️ Audio {duration/60:.0f} mnt — estimasi total proses ±{_est_mnt:.0f} mnt (STT: {_lbl})")
        
        # --- STAGE 2: EXTRACT & CLEAN AUDIO ---
        progress(0.10, desc="🎵 Mengekstrak audio...")
        raw_audio_path = str(job_dir / "raw_audio.mp3")
        
        if not extract_audio_from_source(source_file, raw_audio_path, job_id):
            return "❌ Gagal mengekstrak audio.", {}
        
        # Pita cleaning: 20% -> 38%. Sub-step di dalam clean_audio_full
        # melapor ke sini supaya log progress informatif (bukan stuck).
        def _clean_prog(frac, desc):
            progress(0.20 + 0.18 * frac, desc=desc)
        progress(0.20, desc="🔧 Membersihkan audio (denoise, normalisasi, hapus filler)...")
        master_audio_path = str(job_dir / "master_audio.mp3")
        
        # time_map.json (koordinat source) ditulis agar Generate Video bisa
        # menerjemahkan timestamp master (sudah tanpa gap) ke timeline video.
        if not clean_audio_full(
            raw_audio_path, master_audio_path, job_id,
            time_map_path=str(job_dir / "time_map.json"),
            language=stt_language,
            progress_cb=_clean_prog,
        ):
            return "❌ Gagal membersihkan audio.", {}
        
        # Hapus raw audio setelah cleaning berhasil
        if os.path.exists(raw_audio_path):
            os.remove(raw_audio_path)
        
        # Durasi master audio
        master_duration = get_video_duration(master_audio_path)
        logger.info(f"[{job_id}] Master audio: {master_duration or 0:.1f}s")
        
        # --- STAGE 3: TRANSCRIPTION WITH WORD TIMESTAMPS ---
        # Pita transkripsi: 40% -> 58% (heartbeat tiap 25 dtk di dalam
        # transcribe_audio_full agar job panjang tak dianggap macet).
        def _trans_prog(frac, desc):
            progress(0.40 + 0.18 * frac, desc=desc)
        progress(0.40, desc="🎙️ Transkripsi audio penuh (word-level)...")
        
        segment_transcript = load_cached_transcript(cache_key_str) if cache_key_str else None
        word_segments = []
        
        if segment_transcript is None:
            try:
                segment_transcript, word_segments = transcribe_audio_full(
                    master_audio_path, stt_language, job_id,
                    progress_cb=_trans_prog,
                )
            except Exception as e:
                logger.error(f"[{job_id}] Transkripsi gagal: {e}")
                return f"❌ Transkripsi gagal: {e}", {}
            
            if cache_key_str:
                save_cached_transcript(cache_key_str, segment_transcript)
        else:
            progress(0.50, desc="⚡ Memakai transkrip dari cache...")
            # Untuk cache hit, kita tidak punya word_segments, tapi bisa ekstrak dari transcript
            logger.info(f"[{job_id}] Cache hit, transcript: {len(segment_transcript)} chars")
        
        # Simpan full transcript
        (job_dir / "full_transcript.txt").write_text(segment_transcript, encoding='utf-8')
        
        # Simpan word timestamps (untuk waveform sync di frontend)
        if word_segments:
            import json
            (job_dir / "word_timestamps.json").write_text(
                json.dumps(word_segments, ensure_ascii=False), encoding='utf-8'
            )
        
        # --- STAGE 4: AI ANALYSIS (AUTO CLIPS) ---
        progress(0.60, desc=f"🧠 AI menganalisis untuk cari momen viral ({content_type})...")
        
        # Sub-progress per chunk di pita 60%->79% supaya stage LLM yang
        # lama (antre TPM) tak terlihat stuck di 60%.
        auto_clips = analyze_audio_transcript(
            segment_transcript, content_type, duration_mode, job_id,
            progress_cb=lambda c, t: progress(
                0.60 + 0.19 * (c / t),
                desc=f"🧠 AI menganalisis bagian {c}/{t}..."),
        )
        
        if not auto_clips:
            return "⚠️ Tidak ada momen viral yang ditemukan.", {}
        
        # Geser batas klip ke kalimat utuh (bukan di tengah kalimat) memakai
        # word timestamps. Hanya bisa jika word_segments tersedia (miss cache).
        auto_clips = _snap_clip_boundaries(
            auto_clips, word_segments, min_dur, max_dur, is_auto, job_id
        )
        
        # --- STAGE 5: CUT AUTO CLIPS ---
        progress(0.80, desc="✂️ Memotong klip audio otomatis...")
        
        clips_dir = job_dir / "auto_clips"
        clips_dir.mkdir(exist_ok=True)
        
        final_clips = []
        encoder = get_video_encoder()  # Just for availability, not used for audio
        
        for i, clip in enumerate(auto_clips):
            start, end = clip["start_time"], clip["end_time"]
            
            # Clamp ke durasi master
            if master_duration:
                start = max(0.0, min(start, master_duration))
                end = max(0.0, min(end, master_duration))
            
            if end - start < 5:  # Skip terlalu pendek
                continue
            
            clip_path = str(clips_dir / f"clip_{i+1:02d}_{clip.get('title', 'clip')[:30]}.mp3")
            
            try:
                # Cut audio only (fast, no re-encode video)
                subprocess.run([
                    "ffmpeg", "-y", "-ss", str(start), "-i", master_audio_path,
                    "-to", str(end - start),
                    "-c:a", "libmp3lame", "-b:a", "192k",
                    clip_path
                ], capture_output=True, check=True, timeout=60)
                
                # Simpan transcript per klip
                clip_transcript_path = str(clips_dir / f"clip_{i+1:02d}_transcript.txt")
                
                # Extract transcript segment untuk klip ini
                clip_transcript = _extract_transcript_segment(segment_transcript, start, end)
                Path(clip_transcript_path).write_text(clip_transcript, encoding='utf-8')
                
                final_clips.append({
                    "id": i,
                    "path": clip_path,
                    "title": clip.get("title", f"Klip {i+1}"),
                    "score": clip.get("score", 0),
                    "reason": clip.get("reason", ""),
                    "caption": clip.get("caption", ""),
                    "key_quote": clip.get("key_quote") or "",
                    "start_time": start,
                    "end_time": end,
                    "duration": end - start,
                    "transcript": clip_transcript,
                    "transcript_file": clip_transcript_path,
                })
                
                logger.info(f"[{job_id}] Clip {i+1} done: {start:.1f}s-{end:.1f}s")
                
            except Exception as e:
                logger.warning(f"[{job_id}] Clip {i+1} cut error: {e}")
        
        progress(1.0, desc="✅ Selesai!")
        
        if not final_clips:
            return "⚠️ Semua klip gagal dipotong.", {}
        
        # Build result dict
        result = {
            "master_audio": master_audio_path,
            "master_duration": master_duration,
            "full_transcript": segment_transcript,
            "full_transcript_file": str(job_dir / "full_transcript.txt"),
            "word_timestamps_file": str(job_dir / "word_timestamps.json") if word_segments else None,
            # Peta master→source (interval dipertahankan, koordinat source).
            "time_map_file": str(job_dir / "time_map.json"),
            "auto_clips": final_clips,
            "job_dir": str(job_dir),
            "job_id": job_id,
            "content_type": content_type,
            "duration_mode": duration_mode,
            "language": stt_language,
        }
        
        msg = f"✅ {len(final_clips)} klip audio + 1 master audio berhasil ({content_type}) - Job: {job_id}"
        logger.info(f"[{job_id}] {msg}")
        return msg, result
        
    except Exception as e:
        logger.exception(f"[{job_id}] Audio pipeline error")
        return f"❌ Error: {e}", {}
    
    finally:
        if slot_owner is not None:
            _job_slot.release(slot_owner)
        logger.info(f"=== AUDIO JOB {job_id} END ===")


def _extract_transcript_segment(full_transcript: str, start_sec: float, end_sec: float) -> str:
    """Ekstrak bagian transkrip yang berada dalam rentang waktu tertentu."""
    lines = []
    for line in full_transcript.split('\n'):
        if not line.strip():
            continue
        # Parse format: [start.00s - end.00s] text
        import re
        m = re.match(r'\[(\d+\.?\d*)s\s*-\s*(\d+\.?\d*)s\]\s*(.+)', line)
        if m:
            s, e = float(m.group(1)), float(m.group(2))
            # Overlap check
            if e >= start_sec and s <= end_sec:
                lines.append(line)
        else:
            # Line tanpa timestamp, include jika di tengah
            lines.append(line)
    return "\n".join(lines)


def _save_results_to_file(results: List[Dict]) -> None:
    """Simpan hasil ke JSON file untuk halaman Hasil Klip (reliable cross-page)."""
    try:
        data = []
        for r in results:
            data.append({
                "path": r["path"],
                "title": r.get("title", ""),
                "score": r.get("score", 0),
                "reason": r.get("reason", ""),
                "caption": r.get("caption", ""),
                "start_time": r.get("start_time"),
                "end_time": r.get("end_time"),
                "speaker_mode": r.get("speaker_mode"),
            })
        RESULTS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception as e:
        logger.warning(f"Gagal simpan results file: {e}")


def _load_results_from_file() -> List[Dict]:
    """Load hasil dari JSON file."""
    try:
        if RESULTS_FILE.exists():
            return json.loads(RESULTS_FILE.read_text(encoding='utf-8'))
    except Exception:
        pass
    return []


# ==========================================
# 14. GRADIO UI
# ==========================================

# --- Dark modern theme ---
# Dibangun dari Base() supaya kontrol penuh atas warna dark; font Inter.
CLIPSAI_THEME = gr.themes.Base(
    primary_hue=gr.themes.colors.slate,
    secondary_hue=gr.themes.colors.slate,
    neutral_hue=gr.themes.colors.slate,
    font=[gr.themes.GoogleFont("Inter"), "ui-sans-serif", "system-ui", "-apple-system", "sans-serif"],
    radius_size=gr.themes.sizes.radius_lg,
).set(
    # Latar — premium solid dark, tanpa gradient
    body_background_fill="#0B0F19",
    body_background_fill_dark="#0B0F19",
    background_fill_primary="#111827",
    background_fill_secondary="#0B0F19",
    block_background_fill="#111827",
    block_border_width="1px",
    block_radius="12px",
    block_shadow="none",
    panel_background_fill="#111827",
    border_color_primary="#1F2937",
    # Teks
    body_text_color="#F3F4F6",
    body_text_color_subdued="#9CA3AF",
    block_title_text_color="#F3F4F6",
    block_label_text_color="#9CA3AF",
    # Input
    input_background_fill="#111827",
    input_border_color="#1F2937",
    input_border_color_focus="#3B82F6",
    # Tombol primary — putih solid, teks hitam
    button_primary_background_fill="#FFFFFF",
    button_primary_background_fill_hover="#E5E7EB",
    button_primary_text_color="#000000",
    button_primary_border_color="#FFFFFF",
    button_secondary_background_fill="#1F2937",
    button_secondary_background_fill_hover="#374151",
    button_secondary_text_color="#F3F4F6",
    button_secondary_border_color="#374151",
)

custom_css = """
/* ============ 1. GLOBAL THEME & TYPOGRAPHY ============ */
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

.gradio-container, .gradio-container * {
    font-family: 'Inter', system-ui, -apple-system, sans-serif !important;
    -webkit-font-smoothing: antialiased;
    -moz-osx-font-smoothing: grayscale;
}
html, body, .gradio-container {
    background: #0B0F19 !important;
}
.gradio-container {
    max-width: 1180px !important;
    margin: 0 auto !important;
    color: #F3F4F6;
}
/* Buang shadow bawaan Gradio yang bikin "boxy" */
.block, .form, .gr-box, .gr-block { box-shadow: none !important; }
label span, .gr-check-radio label { color: #9CA3AF !important; }

/* ============ 2. HEADER / BRANDING (bar minimalis kiri) ============ */
.header-banner {
    background: transparent !important;
    box-shadow: none !important;
    border: none !important;
    border-bottom: 1px solid #1F2937 !important;
    border-radius: 0 !important;
    padding: 4px 2px 20px 2px !important;
    text-align: left !important;
    margin-bottom: 28px !important;
    display: flex;
    flex-direction: column;
    align-items: flex-start;
}
.header-banner h1 {
    color: #FFFFFF !important;
    font-size: 1.25rem !important;
    font-weight: 600 !important;
    margin: 0 0 2px 0 !important;
    letter-spacing: -0.2px !important;
}
.header-banner p {
    color: #6B7280 !important;
    font-size: 0.85rem !important;
    font-weight: 400 !important;
    margin: 0 !important;
}

/* ============ 3. LAYOUT DUA KOLOM (equal-height) ============ */
.main-row { gap: 24px !important; align-items: stretch !important; }
.col-left, .col-right { display: flex !important; flex-direction: column !important; gap: 20px !important; }

/* Tiap panel logis = kartu minimalis solid */
.card {
    background: #111827 !important;
    border: 1px solid #1F2937 !important;
    border-radius: 12px !important;
    box-shadow: none !important;
    padding: 20px !important;
}
/* Kolom kanan: kartu Status meregang mengisi tinggi kolom kiri (no empty space) */
.col-right { height: 100% !important; }
.col-right-fill { flex: 1 1 auto !important; display: flex !important; flex-direction: column !important; }

/* Judul seksi (### Input, ### Pengaturan, dst) */
.panel h3, .card h3 {
    color: #F3F4F6 !important;
    font-size: 0.95rem !important;
    font-weight: 600 !important;
    margin: 0 0 12px 0 !important;
}

/* ============ 4. INPUT & UPLOAD ============ */
.panel .gr-textbox, .panel textarea, .panel input[type=text] {
    background: #111827 !important;
    border: 1px solid #1F2937 !important;
    border-radius: 12px !important;
    color: #F3F4F6 !important;
}
.panel .gr-textbox:focus-within,
.panel textarea:focus, .panel input[type=text]:focus {
    border-color: #3B82F6 !important;
    box-shadow: 0 0 0 2px rgba(255,255,255,0.05) !important;
    outline: none !important;
}
/* Area upload file */
.panel .gr-file, .panel [data-testid="block-info"] { color: #9CA3AF !important; }
.panel .file-preview, .panel .gr-file {
    background: #111827 !important;
    border: 1px dashed #374151 !important;
    border-radius: 12px !important;
    color: #9CA3AF !important;
}
.panel .gr-file:hover { border-color: #4B5563 !important; }

/* ============ 5. RADIO → CARD OPTION SELECTOR ============ */
.card-selector fieldset .gr-form,
.card-selector .gr-check-radio,
.card-selector .wrap,
.panel fieldset .gr-form,
.panel .gr-check-radio,
fieldset[data-testid] .wrap {
    display: flex !important;
    flex-wrap: wrap !important;
    gap: 8px !important;
    background: transparent !important;
    border: none !important;
}
/* Sembunyikan bulatan radio bawaan */
.card-selector input[type="radio"],
.panel input[type="radio"] { display: none !important; }

/* Tiap label jadi kartu pilihan */
.card-selector label,
.panel .gr-check-radio label,
.panel fieldset label.svelte-1p9xokt,
.panel fieldset label {
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    background: #1F2937 !important;
    border: 1px solid #374151 !important;
    border-radius: 8px !important;
    padding: 10px 14px !important;
    font-size: 0.875rem !important;
    color: #9CA3AF !important;
    text-align: center !important;
    cursor: pointer !important;
    transition: all 0.2s ease-in-out !important;
    margin: 0 !important;
}
.card-selector label:hover,
.panel .gr-check-radio label:hover,
.panel fieldset label:hover { border-color: #4B5563 !important; color: #E5E7EB !important; }

/* Kondisi terpilih — Gradio memberi class .selected pada label aktif */
.card-selector label.selected,
.card-selector label:has(input[type="radio"]:checked),
.panel .gr-check-radio label.selected,
.panel fieldset label.selected,
.panel label:has(input[type="radio"]:checked) {
    background: #FFFFFF !important;
    border-color: #FFFFFF !important;
    color: #000000 !important;
    font-weight: 600 !important;
}

/* ============ 6. PANEL STATUS & PROGRESS (kanan) ============ */
/* Status box meregang mengisi kartu kanan agar sejajar dgn kolom kiri */
.col-right-fill .status-box { flex: 1 1 auto !important; }
.status-box textarea {
    height: 100% !important;
    min-height: 220px !important;
    background: #0B0F19 !important;
    border: 1px solid #1F2937 !important;
    border-radius: 12px !important;
    color: #9CA3AF !important;
    font-family: ui-monospace, 'SF Mono', 'Cascadia Code', monospace !important;
    font-size: 0.85rem !important;
}
/* Blok Tips — menyatu dengan latar, tanpa box */
.tips-block {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 4px 0 0 0 !important;
}
.tips-block h3 { color: #F3F4F6 !important; }
.tips-block ul { list-style: none !important; padding-left: 0 !important; }
.tips-block li { color: #9CA3AF !important; font-size: 0.9rem !important; margin: 6px 0 !important; }
.tips-block li::before {
    content: "•"; color: #6B7280; font-weight: 800;
    display: inline-block; width: 1em; margin-left: 0;
}

/* ============ 7. TOMBOL AKSI UTAMA (full-width, mengunci layout) ============ */
.generate-btn, .generate-btn button, button.primary {
    width: 100% !important;
    margin-top: 24px !important;
    padding: 14px 0 !important;
    background: #FFFFFF !important;
    color: #000000 !important;
    font-weight: 600 !important;
    font-size: 1rem !important;
    letter-spacing: 0.5px !important;
    border: 1px solid #FFFFFF !important;
    border-radius: 10px !important;
    transition: background 0.2s ease-in-out !important;
    box-shadow: none !important;
}
.generate-btn button:hover, button.primary:hover {
    background: #E5E7EB !important;
    border-color: #E5E7EB !important;
}

/* ============ RESULTS — LIST (video kiri, detail kanan) ============ */
.clips-list { gap: 16px !important; }
.clip-card {
    border: 1px solid #1F2937 !important;
    border-radius: 14px !important;
    padding: 16px !important;
    background: #111827 !important;
    box-shadow: none !important;
    transition: border-color 0.2s ease !important;
}
.clip-card:hover { border-color: #374151 !important; }
.clip-card video { border-radius: 10px !important; background: #000; }

.score-badge {
    display: inline-block; padding: 4px 12px; border-radius: 999px;
    font-weight: 700; font-size: 0.82em; color: #fff; letter-spacing: 0.2px;
}
.score-high { background: #10B981; }
.score-mid  { background: #F59E0B; }
.score-low  { background: #4B5563; }

.clip-title { font-weight: 600; font-size: 1.1em; margin: 8px 0 6px; line-height: 1.35; color: #F3F4F6; }
.clip-reason { font-size: 0.88em; color: #9CA3AF; margin: 0 0 6px; }
.hashtag-chip {
    display: inline-block; background: #1F2937; color: #9CA3AF;
    padding: 2px 10px; border-radius: 999px; font-size: 0.78em;
    font-weight: 500; margin: 2px 4px 2px 0;
}
"""

MAX_CLIPS = 10


def _score_tier_class(score: int) -> str:
    if score >= 80:
        return "score-high"
    if score >= 60:
        return "score-mid"
    return "score-low"


def _extract_hashtags(caption: str) -> List[str]:
    """Ambil hashtag dari caption untuk ditampilkan sebagai chip."""
    return re.findall(r"#[\wÀ-ÿ]+", caption or "")


def _clip_header_html(index: int, title: str, score: int, reason: str, caption: str) -> str:
    """HTML header kartu klip gaya vizard: badge skor + judul + alasan + chip hashtag."""
    tier = _score_tier_class(score)
    tags = _extract_hashtags(caption)[:5]
    chips = "".join(f'<span class="hashtag-chip">{t}</span>' for t in tags)
    reason_html = f'<div class="clip-reason">{reason}</div>' if reason else ""
    chips_html = f'<div style="margin-top:6px">{chips}</div>' if chips else ""
    return (
        f'<div style="display:flex;align-items:center;gap:8px;margin-bottom:2px;">'
        f'<span class="score-badge {tier}">🔥 {score}</span>'
        f'<span style="opacity:0.55;font-size:0.8em;font-weight:600;">#{index}</span>'
        f'</div>'
        f'<div class="clip-title">{title}</div>'
        f'{reason_html}{chips_html}'
    )


def _build_clip_card_updates(results: List[Dict]) -> List:
    """Bangun list gr.update() untuk slot clip-card statis (grid gaya vizard)."""
    updates = []
    for i in range(MAX_CLIPS):
        if i < len(results):
            r = results[i]
            score = int(r.get('score', 0) or 0)
            title = r.get('title') or f"Klip {i+1}"
            reason = r.get('reason', '')
            caption_text = r.get('caption', '')
            header_html = _clip_header_html(i + 1, title, score, reason, caption_text)
            updates.append(gr.update(visible=True))           # card column
            updates.append(gr.update(value=r['path']))        # video
            updates.append(gr.update(value=header_html))      # header (badge/title/tags)
            updates.append(gr.update(value=caption_text))     # caption box
            updates.append(gr.update(value=r['path']))        # download
            updates.append(gr.update(value="📋 Salin"))       # copy btn label
        else:
            updates.append(gr.update(visible=False))
            updates.append(gr.update())
            updates.append(gr.update(value=""))
            updates.append(gr.update(value=""))
            updates.append(gr.update())
            updates.append(gr.update(value="📋 Salin"))
    return updates


def _revert_copy_label():
    time.sleep(1.5)
    return gr.update(value="📋 Salin")


# --- BUILD APP ---
with gr.Blocks(
    title="ClipSAI Pro - AI Viral Clipper",
    theme=CLIPSAI_THEME,
    css=custom_css,
) as app:

    results_state = gr.BrowserState([], storage_key="clipsai_last_results")

    # ====== HALAMAN 1: GENERATE ======
    # Inject CSS via <style> juga — jaminan styling sampai ke halaman ini
    # (css= di Blocks kadang tak menjangkau sub-page route di sebagian versi Gradio).
    gr.HTML(f"<style>{custom_css}</style>")
    gr.HTML("""
    <div class="header-banner">
        <h1>✦ ClipSAI Pro</h1>
        <p>AI-Powered Viral Clipper</p>
    </div>
    """)

    with gr.Row(equal_height=True, elem_classes="main-row"):
        # ---------- KOLOM KIRI: Input + Pengaturan ----------
        with gr.Column(scale=1, elem_classes="col-left"):
            with gr.Group(elem_classes="card panel"):
                gr.Markdown("### Input")

                input_source = gr.Textbox(
                    label="YouTube URL",
                    placeholder="https://www.youtube.com/watch?v=...",
                    lines=1
                )
                input_file = gr.File(
                    label="Atau Upload Video",
                    file_types=["video"],
                    type="filepath"
                )

            with gr.Group(elem_classes="card panel"):
                gr.Markdown("### Pengaturan")

                content_type = gr.Radio(
                    choices=["Dakwah", "Podcast", "Lainnya"],
                    value="Lainnya",
                    label="Jenis Konten",
                    info="AI menyesuaikan analisis untuk jenis konten ini",
                    elem_classes="card-selector"
                )
                duration_mode = gr.Radio(
                    choices=list(DURATION_PRESETS.keys()),
                    value=DEFAULT_DURATION_PRESET,
                    label="Durasi Klip",
                    elem_classes="card-selector"
                )
                aspect_ratio = gr.Radio(
                    choices=list(ASPECT_RATIOS.keys()),
                    value=DEFAULT_ASPECT_RATIO,
                    label="Dimensi Output",
                    info="Pilih sesuai platform tujuan posting",
                    elem_classes="card-selector"
                )

                with gr.Accordion("⚙️ Info Konfigurasi", open=False):
                    gr.Markdown(f"""
                    - **LLM**: {BACKEND_LABELS.get(LLM_BACKEND, LLM_BACKEND)} (fallback: {' → '.join(BACKEND_LABELS.get(b, b) for b in _llm_fallback_order()[1:])})
                    - **STT**: {'YouTube sub → ' if TRY_YOUTUBE_SUBS else ''}{'Groq ' + GROQ_MODEL if STT_BACKEND == 'groq' else 'Whisper lokal (' + WHISPER_MODEL_SIZE + ')'}
                    - **Encoder**: auto-detect (NVENC/libx264)
                    - **Parallel**: {MAX_PARALLEL_CHUNKS} chunk, {CUT_WORKERS} cut workers
                    - **Max video**: {MAX_VIDEO_MINUTES} menit
                    - **Klip**: {MIN_CLIPS_AUTO}-{MAX_CLIPS_AUTO} (otomatis dari panjang video)
                    """)

        # ---------- KOLOM KANAN: Status + Tips ----------
        with gr.Column(scale=1, elem_classes="col-right"):
            with gr.Group(elem_classes="card panel col-right-fill"):
                gr.Markdown("### Status")

                status_text = gr.Textbox(
                    label="Progress",
                    interactive=False,
                    placeholder="Menunggu input...",
                    lines=12,
                    elem_classes="status-box"
                )

                goto_results_html = gr.HTML(visible=False)

                gr.Markdown("""
                ### Tips
                - **Dakwah**: Fokus momen menyentuh, storytelling islami
                - **Podcast**: Insight, cerita, tips, chemistry pembicara
                - **Lainnya**: Balanced untuk semua jenis konten

                Hasil klip muncul di halaman **"Hasil Klip"** setelah selesai.
                """, elem_classes="tips-block")

    # ---------- TOMBOL AKSI: full-width, mengunci layout di bawah ----------
    run_btn = gr.Button(
        "Generate Viral Clips",
        variant="primary",
        size="lg",
        elem_classes="generate-btn"
    )

    def run_pipeline_wrapper(url, file, content, dur_mode, ar):
        source = url if url else file
        status_msg, results = process_clip_pipeline(source, dur_mode, content, ar)

        if results:
            link_html = (
                '<a href="/hasil-klip" target="_self" '
                'onclick="event.preventDefault(); '
                'setTimeout(() => { window.location.href=\'/hasil-klip\'; }, 400); return false;" '
                'style="display:inline-block;margin-top:12px;padding:11px 22px;'
                'background:#FFFFFF;color:#000000;letter-spacing:0.3px;'
                'border-radius:10px;text-decoration:none;font-weight:600;font-size:0.95em;">'
                'Buka Hasil Klip →</a>'
            )
            return status_msg, results, gr.update(value=link_html, visible=True)
        return status_msg, results, gr.update(value="", visible=False)

    run_btn.click(
        fn=run_pipeline_wrapper,
        inputs=[input_source, input_file, content_type, duration_mode, aspect_ratio],
        outputs=[status_text, results_state, goto_results_html]
    )

# ====== HALAMAN 2: HASIL KLIP ======
with app.route("Hasil Klip", "/hasil-klip") as results_page:

    # Inject CSS di halaman route juga (lihat catatan di halaman Home).
    gr.HTML(f"<style>{custom_css}</style>")
    gr.HTML("""
    <div class="header-banner">
        <h1>✦ Hasil Klip</h1>
        <p>Klip viral hasil generate terakhir</p>
    </div>
    """)

    empty_state_md = gr.Markdown(
        "Belum ada klip. Generate dulu di halaman **Home**.",
        visible=True
    )

    clip_cards, clip_videos, clip_titles = [], [], []
    clip_captions, clip_downloads, clip_copy_btns = [], [], []

    # Layout LIST: tiap klip satu baris — video di kiri, detail di kanan.
    with gr.Column(elem_classes="clips-list"):
        for _i in range(MAX_CLIPS):
            with gr.Row(visible=False, elem_classes="clip-card") as _card:
                with gr.Column(scale=2, min_width=220):
                    _video = gr.Video(show_label=False, height=380)
                with gr.Column(scale=3):
                    _title_md = gr.HTML()
                    _caption = gr.Textbox(
                        label="📱 Caption (bisa diedit)",
                        lines=4,
                        show_label=True,
                    )
                    with gr.Row():
                        _copy_btn = gr.Button("📋 Salin", size="sm")
                        _download = gr.DownloadButton("⬇️ Download", size="sm")
                    _copy_btn.click(
                        fn=None, inputs=[_caption], outputs=[_copy_btn],
                        js="(caption) => { navigator.clipboard.writeText(caption || ''); return ['✅ Tersalin!']; }"
                    ).then(fn=_revert_copy_label, outputs=[_copy_btn])
            clip_cards.append(_card)
            clip_videos.append(_video)
            clip_titles.append(_title_md)
            clip_captions.append(_caption)
            clip_downloads.append(_download)
            clip_copy_btns.append(_copy_btn)

    clip_outputs = [empty_state_md]
    for i in range(MAX_CLIPS):
        clip_outputs += [clip_cards[i], clip_videos[i], clip_titles[i],
                         clip_captions[i], clip_downloads[i], clip_copy_btns[i]]

    def load_results_page(browser_results: List[Dict]):
        # Prioritas: file-based state (reliable), fallback ke BrowserState
        results = _load_results_from_file()
        if not results and browser_results:
            results = browser_results

        updates = [gr.update(visible=not results)]
        updates += _build_clip_card_updates(results or [])
        return updates

    results_page.load(
        fn=load_results_page,
        inputs=[results_state],
        outputs=clip_outputs
    )

# ==========================================
# 15. APPLICATION LAUNCH
# ==========================================
if __name__ == "__main__":
    # NOTE: theme & css HARUS di gr.Blocks(), bukan di launch() (diabaikan diam-diam).
    launch_kwargs = dict(
        server_name=config['app']['server_host'],
        server_port=config['app']['server_port'],
        show_error=True,
        allowed_paths=[str(OUTPUT_DIR.resolve())],
    )
    if AUTH_USERNAME and AUTH_PASSWORD:
        launch_kwargs["auth"] = (AUTH_USERNAME, AUTH_PASSWORD)

    app.queue(default_concurrency_limit=MAX_CONCURRENT_JOBS).launch(**launch_kwargs)
