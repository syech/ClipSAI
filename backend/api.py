"""
ClipSAI — FastAPI backend (Jalur B).

Membungkus pipeline yang SUDAH ADA di app.py tanpa mengubah logikanya.
Gradio lama tetap utuh sebagai cadangan; file ini hanya mengimpor fungsi
`process_clip_pipeline` dan konfigurasi presetnya, lalu menyajikannya sebagai
REST API berbasis job (cocok untuk pipeline yang berjalan lama).

Jalankan:  uvicorn backend.api:api --reload --port 8000
"""
from __future__ import annotations

import os
import sys
import subprocess
import threading
import time
import uuid
import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

# --- pastikan folder backend/ ada di sys.path agar `import app` / `import
# active_speaker` berhasil, dan alias "app" menunjuk ke app.py milik backend.
BACKEND_DIR = Path(__file__).resolve().parent
ROOT = BACKEND_DIR.parent
for _p in (ROOT, BACKEND_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# Mengimpor app.py TIDAK men-launch Gradio (dilindungi if __name__ == "__main__").
# Alias "app" juga didaftarkan di sys.modules supaya `from active_speaker import
# render_clip` di dalam process_clip_pipeline tidak memicu impor ulang app.py
# (yang akan memuat model Whisper kedua kali).
# config.yaml ada di root project; sys.path juga sudah memuat backend/.
import app as clipsai  # noqa: E402
sys.modules.setdefault("app", clipsai)

from fastapi import FastAPI, UploadFile, File, Form, HTTPException  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import StreamingResponse, FileResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

api = FastAPI(title="ClipSAI API", version="0.1.0")

# Frontend Next.js jalan di :3000 saat dev — izinkan CORS.
api.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==========================================
# Job store (in-memory)
# ==========================================
@dataclass
class Job:
    id: str
    status: str = "pending"          # pending | running | done | error
    percent: float = 0.0
    desc: str = "Menunggu..."
    logs: List[str] = field(default_factory=list)
    result: Optional[List[Dict[str, Any]]] = None
    message: str = ""
    error: Optional[str] = None
    finished: bool = False
    # Metadata project (dipersistkan ke meta.json di folder job).
    title: str = ""
    created_at: float = field(default_factory=time.time)
    saved: bool = False              # project yang belum disave dihapus otomatis >24 jam
    finished_at: Optional[float] = None  # kapan job selesai (done/error), untuk batasi memori
    # Setelan render job — diperlukan untuk recut/re-layout per klip.
    content_type: str = "Lainnya"
    aspect_ratio: Optional[str] = None
    language: str = "id"             # bahasa STT: id | en | ar
    # Folder job di disk. Ditulis di meta.json saat job MULAI supaya job yang
    # mati di tengah proses (restart/crash) masih bisa ditemukan & ditandai.
    job_dir: Optional[str] = None
    # Jenis job: "video" (klip video) atau "audio" (full clear audio + auto clips).
    is_audio: bool = False
    # Denyut terakhir pipeline (detik epoch). Watchdog mencabut slot job yang
    # sudah lama tak berdenyut (macet/hang) supaya antrean tidak tersandera.
    last_heartbeat: float = field(default_factory=time.time)
    # Kapan pipeline benar-benar mulai jalan (bukan creation/antre) —
    # dipakai hitung ETA & elapsed.
    started_at: float = 0.0
    # Log event append-only + Condition → banyak konsumen SSE bisa membaca dari
    # awal (tahan reconnect & React strict-mode yang mount dua kali).
    _events: List[Dict[str, Any]] = field(default_factory=list)
    _cond: threading.Condition = field(default_factory=threading.Condition)

    def emit(self, event: Dict[str, Any]) -> None:
        with self._cond:
            self._events.append(event)
            self._cond.notify_all()

    def finish(self) -> None:
        with self._cond:
            self.finished = True
            self._cond.notify_all()


JOBS: Dict[str, Job] = {}
_JOBS_LOCK = threading.Lock()


def _get_job(job_id: str) -> Optional[Job]:
    """Ambil job dari store dengan kunci supaya konsisten dengan cleanup."""
    with _JOBS_LOCK:
        return JOBS.get(job_id)

# Recut (render ulang satu klip) berat di GPU — serialkan dgn satu lock global
# supaya tak bentrok dengan pipeline job utama maupun recut lain.
_RECUT_LOCK = threading.Lock()

# Job macet dianggap mati bila tak berdenyut selama ini (detik). Tahap
# terpanjang yang wajar ~ transkripsi video 3 jam (~15 menit); 30 menit
# memberi ruang lega sebelum slot dicabut paksa.
JOB_STALL_TIMEOUT_SECONDS = 30 * 60

# folder upload sementara untuk file video dari user
UPLOAD_DIR = clipsai.OUTPUT_DIR / "_uploads"
UPLOAD_DIR.mkdir(exist_ok=True, parents=True)

# Project yang belum disave dihapus otomatis setelah ambang ini.
UNSAVED_TTL_SECONDS = 24 * 60 * 60
_CLEANUP_INTERVAL = 60 * 60  # cek tiap jam


def _job_dir(job: Job) -> Optional[Path]:
    """Folder job: pakai `job_dir` yang dicatat saat mulai, atau turunkan dari
    path klip pertama (job hasil restart lama)."""
    if job.job_dir:
        return Path(job.job_dir)
    for c in job.result or []:
        p = c.get("_path")
        if p:
            return Path(p).parent
    return None


def _save_meta(job: Job) -> None:
    """Tulis meta.json ke folder job agar bertahan lewat restart server."""
    d = _job_dir(job)
    if not d or not d.is_dir():
        return
    meta = {
        "id": job.id,
        "title": job.title,
        "created_at": job.created_at,
        "saved": job.saved,
        "message": job.message,
        "status": job.status,
        "finished_at": job.finished_at,
        "content_type": job.content_type,
        "aspect_ratio": job.aspect_ratio,
        "language": job.language,
        "is_audio": job.is_audio,
        "job_dir": job.job_dir or (str(_job_dir(job)) if _job_dir(job) else None),
    }
    # Job audio & job video punya struktur hasil berbeda — jangan samakan.
    if job.is_audio:
        audio = (job.result or [{}])[0] if job.result else {}
        meta["audio"] = {
            "master_audio": audio.get("master_audio"),
            "master_duration": audio.get("master_duration"),
            "full_transcript_file": audio.get("full_transcript_file"),
            "word_timestamps_file": audio.get("word_timestamps_file"),
            "time_map_file": audio.get("time_map_file"),
            "auto_clips": [
                {
                    "id": c.get("id"),
                    "title": c.get("title", ""),
                    "score": c.get("score", 0),
                    "reason": c.get("reason", ""),
                    "caption": c.get("caption", ""),
                    "key_quote": c.get("key_quote") or "",
                    "path": c.get("path"),
                    "start_time": c.get("start_time"),
                    "end_time": c.get("end_time"),
                    "transcript_file": c.get("transcript_file"),
                }
                for c in (audio.get("auto_clips") or [])
            ],
        }
    else:
        meta["clips"] = [
            {
                "id": c["id"],
                "title": c.get("title", ""),
                "score": c.get("score", 0),
                "reason": c.get("reason", ""),
                "caption": c.get("caption", ""),
                "filename": Path(c["_path"]).name,
                "start_time": c.get("start_time"),
                "end_time": c.get("end_time"),
                "speaker_mode": c.get("speaker_mode"),
            }
            for c in (job.result or [])
        ]
    try:
        meta_path = d / "meta.json.tmp"
        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(meta_path, d / "meta.json")
    except Exception as e:  # noqa: BLE001
        print(f"[meta] gagal simpan {job.id}: {e}", file=sys.stderr)


def _write_meta_early(job: Job) -> None:
    """Tulis meta ringkas SEGERA saat job mulai (status running).

    Tanpa ini job yang mati di tengah proses tak punya meta.json sama sekali:
    `_load_jobs` melewatinya dan folder beserta video sumber tertinggal sebagai
    orphan. Meta awal membuat job tetap terlacak & bisa ditandai interrupted
    saat boot berikutnya.
    """
    d = _job_dir(job)
    if not d:
        return
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(
            json.dumps({
                "id": job.id,
                "title": job.title,
                "created_at": job.created_at,
                "saved": job.saved,
                "status": "running",
                "finished_at": None,
                "content_type": job.content_type,
                "aspect_ratio": job.aspect_ratio,
                "language": job.language,
                "is_audio": job.is_audio,
                "job_dir": str(d),
                "clips": [],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:  # noqa: BLE001
        print(f"[meta] gagal tulis awal {job.id}: {e}", file=sys.stderr)


def _load_jobs() -> None:
    """Pindai folder job saat startup, rekonstruksi Job dari meta.json."""
    root = clipsai.JOBS_DIR
    if not root.is_dir():
        return
    for d in root.iterdir():
        meta_file = d / "meta.json"
        if not (d.is_dir() and meta_file.is_file()):
            continue
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        status = meta.get("status", "done")
        # Job yang tercatat masih berjalan padahal server baru start = prosesnya
        # mati bersama server sebelumnya. Tandai interrupted (bukan biarkan
        # "running" selamanya) dan tulis balik supaya tidak diulang tiap boot.
        interrupted = status in ("running", "pending")
        if interrupted:
            status = "error"
            meta["status"] = "error"
            meta["message"] = "Job terhenti karena server restart sebelum selesai."
            meta["finished_at"] = time.time()
            try:
                meta_file.write_text(
                    json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception:
                pass
        job = Job(
            id=meta["id"],
            status=status,
            title=meta.get("title", ""),
            created_at=meta.get("created_at", time.time()),
            saved=meta.get("saved", False),
            message=meta.get("message", ""),
            content_type=meta.get("content_type", "Lainnya"),
            aspect_ratio=meta.get("aspect_ratio"),
            language=meta.get("language", "id"),
            is_audio=bool(meta.get("is_audio", False)),
            job_dir=meta.get("job_dir") or str(d),
            percent=100.0 if not interrupted else 0.0,
            finished=True,
            error=("Job terhenti karena server restart." if interrupted else None),
            # Dipakai pemangkasan memori; meta lama tanpa field ini pakai
            # created_at supaya job hasil restart tetap bisa dipangkas.
            finished_at=meta.get("finished_at") or meta.get("created_at"),
        )
        # Folder job bisa berupa path relatif (meta lama/disuntik) — jadikan
        # absolut supaya _job_dir() selalu menunjuk folder yang benar.
        try:
            p = Path(job.job_dir)
            if not p.is_absolute():
                job.job_dir = str((BACKEND_DIR.parent / p).resolve())
        except Exception:
            pass
        # Job yang masih "running" saat server baru start pasti mati bersama
        # server lama. Selain menandainya error, bersihkan sisa yang tak lagi
        # terpakai: file upload separuh di UPLOAD_DIR dan folder job yang belum
        # punya klip (unduhan/ekstraksi yang terputus).
        if interrupted:
            try:
                for f in UPLOAD_DIR.glob("*"):
                    if f.is_file():
                        f.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            try:
                has_output = bool(meta.get("clips") or meta.get("audio"))
                if not has_output and Path(job.job_dir).is_dir():
                    shutil.rmtree(job.job_dir, ignore_errors=True)
            except Exception:  # noqa: BLE001
                pass
            _save_meta(job)
        if job.is_audio:
            # Job audio: hasil disimpan di key "audio", bukan "clips".
            audio = meta.get("audio") or {}
            # Transkrip penuh dibaca ulang dari file — terlalu besar untuk meta.json.
            transcript_text = None
            tfile = audio.get("full_transcript_file")
            if tfile and Path(tfile).is_file():
                try:
                    transcript_text = Path(tfile).read_text(encoding="utf-8")
                except Exception:  # noqa: BLE001
                    transcript_text = None
            job.result = [{
                "master_audio": audio.get("master_audio"),
                "master_duration": audio.get("master_duration"),
                "full_transcript": transcript_text,
                "full_transcript_file": tfile,
                "word_timestamps_file": audio.get("word_timestamps_file"),
                "time_map_file": audio.get("time_map_file"),
                "auto_clips": audio.get("auto_clips") or [],
                "job_dir": str(job.job_dir),
                "content_type": job.content_type,
                "language": job.language,
            }]
        else:
            job.result = [
                {
                    "id": c["id"],
                    "title": c.get("title", ""),
                    "score": c.get("score", 0),
                    "reason": c.get("reason", ""),
                    "caption": c.get("caption", ""),
                    "video_url": f"/jobs/{job.id}/clips/{c['id']}/video",
                    "_path": str(d / c["filename"]),
                    "start_time": c.get("start_time"),
                    "end_time": c.get("end_time"),
                    "speaker_mode": c.get("speaker_mode"),
                }
                for c in meta.get("clips", [])
            ]
        with _JOBS_LOCK:
            JOBS[job.id] = job


def _cleanup_unsaved() -> int:
    """
    Kebersihan job:
      - Belum disave & melewati TTL → hapus folder dari disk DAN buang dari JOBS.
      - Sudah selesai (done/error) & finished_at melewati TTL → buang dari JOBS
        (memori) TAPI biarkan file on-disk utuh. Project yang sudah DISAVE tidak
        dipangkas; folder yang sudah hilang dari disk tetap dibuang dari memori.
    Return jumlah entri yang dibuang dari JOBS.
    """
    now = time.time()
    removed = 0
    with _JOBS_LOCK:
        snapshot = list(JOBS.values())
    for job in snapshot:
        # --- project belum disave yang kadaluarsa: buang dari disk + memori ---
        if (not job.saved and job.status != "running"
                and now - job.created_at >= UNSAVED_TTL_SECONDS):
            d = _job_dir(job)
            try:
                if d and d.is_dir():
                    shutil.rmtree(d, ignore_errors=True)
            except Exception as e:  # noqa: BLE001
                print(f"[cleanup] gagal hapus disk {job.id}: {e}", file=sys.stderr)
            with _JOBS_LOCK:
                JOBS.pop(job.id, None)
            removed += 1
            continue

        # --- job selesai yang folder disk-nya sudah lenyap: buang dari memori ---
        # Project yang DISAVE sengaja TIDAK dipangkas: kalau dibuang dari JOBS,
        # halaman Hasil/Editor-nya 404 walau file masih ada di disk. Jumlah
        # project disave kecil (dikurasi user), jadi tak membebani memori.
        if (job.status in ("done", "error") and job.finished_at is not None
                and now - job.finished_at >= UNSAVED_TTL_SECONDS):
            d = _job_dir(job)
            if job.saved and d and d.is_dir():
                continue
            with _JOBS_LOCK:
                JOBS.pop(job.id, None)
            removed += 1
            continue

    return removed


def _watchdog_sweep() -> int:
    """Tandai job macet (tak berdenyut) sebagai error & lepas slot GPU-nya.

    Job yang menggantung (yt-dlp/ollama hang, ffmpeg deadlock) menghabiskan
    satu-satunya slot `max_concurrent_jobs`, sehingga semua job berikutnya
    ditolak sampai server di-restart. Watchdog mencabut slot itu tanpa mematikan
    thread yang sedang jalan (thread lama boleh berjalan terus, slotnya sudah
    dipakai job lain). Return jumlah job yang ditandai macet.
    """
    now = time.time()
    marked = 0
    with _JOBS_LOCK:
        snapshot = list(JOBS.values())
    for job in snapshot:
        if job.status != "running":
            continue
        idle = now - job.last_heartbeat
        if idle < JOB_STALL_TIMEOUT_SECONDS:
            continue
        # Cabut slot dulu (job lain boleh mulai), lalu tandai error.
        if clipsai._job_slot.force_release(job.id):
            job.error = (
                f"Job macet (tidak berdenyut {idle:.0f}s) — slot dilepas agar "
                "job berikutnya bisa jalan. Folder sisa bisa dihapus manual."
            )
            job.status = "error"
            job.finished_at = now
            _save_meta(job)
            job.emit({"type": "error", "error": job.error})
            job.finish()
            marked += 1
            print(f"[watchdog] job {job.id} macet {idle:.0f}s → error", file=sys.stderr)
    return marked


def _watchdog_loop() -> None:
    while True:
        time.sleep(60)
        try:
            _watchdog_sweep()
        except Exception as e:  # noqa: BLE001
            print(f"[watchdog] error: {e}", file=sys.stderr)


def _cleanup_loop() -> None:
    while True:
        time.sleep(_CLEANUP_INTERVAL)
        try:
            n = _cleanup_unsaved()
            if n:
                print(f"[cleanup] {n} entri job kadaluarsa dibersihkan (>24 jam).")
        except Exception as e:  # noqa: BLE001
            print(f"[cleanup] error: {e}", file=sys.stderr)


@api.on_event("startup")
def _on_startup() -> None:
    _load_jobs()          # job "running" saat boot → tandai interrupted
    _cleanup_unsaved()    # sapu yang kadaluarsa saat boot
    # Reset semaphore yang mungkin terkunci pekerja mati tadi (crash/reload).
    # Tanpa ini, slot tetap "dipakai" dan job baru gagal (429) selamanya.
    clipsai._job_slot = clipsai._JobSlot(clipsai.MAX_CONCURRENT_JOBS)
    threading.Thread(target=_cleanup_loop, daemon=True, name="cleanup").start()
    threading.Thread(target=_watchdog_loop, daemon=True, name="watchdog").start()


class _ProgressBridge:
    """Meniru antarmuka gr.Progress: dipanggil sebagai progress(fraction, desc=...).

    Setiap panggilan memperbarui state job dan mendorong event ke antrian SSE.
    """

    def __init__(self, job: Job):
        self.job = job

    def __call__(self, fraction: float = 0.0, desc: str = "", **_kwargs) -> None:
        self.job.percent = round(float(fraction) * 100, 1)
        # Setiap kemajuan = tanda hidup; watchdog memakai ini untuk membedakan
        # job yang lambat normal dari job yang benar-benar macet.
        self.job.last_heartbeat = time.time()
        if desc:
            self.job.desc = desc
            self.job.logs.append(desc)
        # ETA linear: sisa = elapsed/p * (100-p). Baru valid setelah p > 2%,
        # karena di bawah itu rasionya terlalu liar untuk ditampilkan.
        eta_sec = None
        if self.job.started_at > 0 and self.job.percent > 2:
            elapsed = time.time() - self.job.started_at
            eta_sec = int(elapsed * (100 - self.job.percent) / self.job.percent)
        self.job.emit({
            "type": "progress",
            "percent": self.job.percent,
            "desc": self.job.desc,
            "log": desc,
            "eta_sec": eta_sec,
        })

    # beberapa kode Gradio memakai progress.tqdm(...) — sediakan no-op yang aman
    def tqdm(self, iterable=None, *_a, **_k):
        return iterable if iterable is not None else []


def _run_job(job: Job, source: str, duration_mode: str,
             content_type: str, aspect_ratio: str, speaker_mode: str) -> None:
    """Dijalankan di thread terpisah: memanggil pipeline asli."""
    job.status = "running"
    job.started_at = time.time()
    job.last_heartbeat = time.time()
    bridge = _ProgressBridge(job)
    # Job upload: pindahkan file ke job_dir/source.mp4 SEBELUM pipeline berjalan,
    # supaya (a) recut menemukannya dan (b) kalau job gagal, file ikut terhapus
    # bersama folder job — dulu file tertinggal di UPLOAD_DIR selamanya.
    # Path lama dibiarkan sampai pipeline selesai karena pipeline membaca path itu.
    try:
        message, results = clipsai.process_clip_pipeline(
            source, duration_mode, content_type, aspect_ratio,
            speaker_mode=speaker_mode, language=job.language, progress=bridge,
            job_id=job.id,
        )
        # Pipeline melaporkan kegagalan lewat string "❌"/"⚠️" + list kosong,
        # bukan exception. Tanpa pemeriksaan ini job tampak "done" 100% padahal
        # tak ada klip — frontend lalu menampilkan halaman hasil kosong.
        if not results:
            raise RuntimeError(message or "Pipeline tidak menghasilkan klip.")
        # ubah path file lokal → URL yang bisa di-serve frontend
        serialized = []
        for idx, clip in enumerate(results or []):
            serialized.append({
                "id": idx,
                "title": clip.get("title", f"Klip {idx + 1}"),
                "score": clip.get("score", 0),
                "reason": clip.get("reason", ""),
                "caption": clip.get("caption", ""),
                "video_url": f"/jobs/{job.id}/clips/{idx}/video",
                "_path": clip["path"],
                # Metadata editor per-klip (trim + recut/re-layout).
                "start_time": clip.get("start_time"),
                "end_time": clip.get("end_time"),
                "speaker_mode": clip.get("speaker_mode"),
            })
        job.result = serialized
        # Job URL sudah menaruh source.mp4 di folder job (dipertahankan pipeline).
        # Job upload memproses file di UPLOAD_DIR (di luar folder job) — pindahkan
        # ke job_dir/source.mp4 supaya recut bisa menemukannya DAN cleanup folder
        # job ikut menghapusnya (konsisten "hapus bareng project").
        try:
            d = _job_dir(job)
            src_path = Path(source)
            if (d and d.is_dir() and src_path.is_file()
                    and src_path.parent == UPLOAD_DIR):
                dest = d / "source.mp4"
                if not dest.exists():
                    shutil.move(str(src_path), str(dest))
        except Exception as e:  # noqa: BLE001
            print(f"[source] gagal pindah upload {job.id}: {e}", file=sys.stderr)
        job.message = message
        job.status = "done"
        job.percent = 100.0
        job.finished_at = time.time()
        _save_meta(job)  # persist ke disk supaya bertahan lewat restart
        job.emit({"type": "done", "message": message, "count": len(serialized)})
    except Exception as e:  # noqa: BLE001
        job.error = str(e)
        job.status = "error"
        job.finished_at = time.time()
        # Bersihkan sisa job yang gagal: file upload di UPLOAD_DIR dan folder job
        # (unduhan parsial / source.mp4 setengah jadi). Tanpa ini keduanya
        # menumpuk dan tak pernah tersentuh cleanup (cleanup hanya memindai
        # folder dengan meta.json). Job yang berhasil dibiarkan utuh.
        try:
            src_path = Path(source)
            if src_path.is_file() and src_path.parent == UPLOAD_DIR:
                src_path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            d = _job_dir(job)
            if d and d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
        # Meta ditulis ulang dengan status error (bukan dihapus) supaya job yang
        # gagal tetap terlihat & bisa dibersihkan normal; meta awal "running"
        # tidak boleh tertinggal dan salah ditandai interrupted saat boot.
        _save_meta(job)
        job.emit({"type": "error", "error": str(e)})
    finally:
        # Selalu lepas slot: job yang gagal/timeout tidak boleh menyandera
        # antrean. force_release aman walau slot sudah dicabut watchdog.
        clipsai._job_slot.force_release(job.id)
        job.finish()  # tandai selesai → tutup semua stream SSE


# ==========================================
# Endpoints
# ==========================================
@api.get("/options")
def get_options() -> Dict[str, Any]:
    """Preset yang dipakai frontend untuk membangun form Settings."""
    return {
        "content_types": list(clipsai.CONTENT_PROFILES.keys()),
        "durations": list(clipsai.DURATION_PRESETS.keys()),
        "aspect_ratios": list(clipsai.ASPECT_RATIOS.keys()),
        "stt": clipsai.stt_status(),
        "llm": clipsai.llm_status(),
        "defaults": {
            "duration": clipsai.DEFAULT_DURATION_PRESET,
            "aspect_ratio": clipsai.DEFAULT_ASPECT_RATIO,
            "content_type": "Lainnya",
            "speaker_layout": clipsai.get_cfg("video.speaker_layout_default", "auto"),
        },
    }


def _mask_key(key: Optional[str]) -> str:
    """Tampilkan hanya 4 karakter terakhir — key penuh tidak pernah dikirim
    ke frontend."""
    return f"…{key[-4:]}" if key else ""


class SettingsUpdate(BaseModel):
    groq_api_key: Optional[str] = None
    stt_backend: Optional[str] = None
    llm_backend: Optional[str] = None


@api.get("/settings")
def get_settings() -> Dict[str, Any]:
    """Setelan aktif untuk panel Settings: backend yang berlaku sekarang
    (settings_runtime.json menang atas config.yaml) + status jalur STT/LLM."""
    s = clipsai.load_runtime_settings()
    return {
        "stt_backend": s.get("stt_backend") or clipsai.STT_BACKEND,
        "llm_backend": s.get("llm_backend") or clipsai.LLM_BACKEND,
        "groq_api_key_masked": _mask_key(clipsai.get_groq_key()),
        "has_groq_key": clipsai.has_groq(),
        "stt_status": clipsai.stt_status(),
        "llm_status": clipsai.llm_status(),
    }


@api.post("/settings")
def update_settings(body: SettingsUpdate) -> Dict[str, Any]:
    """Simpan setelan user — langsung aktif tanpa restart backend."""
    payload: Dict[str, str] = {}
    if body.groq_api_key:
        payload["groq_api_key"] = body.groq_api_key.strip()
    if body.stt_backend in ("whisper", "groq"):
        payload["stt_backend"] = body.stt_backend
    if body.llm_backend in ("groq", "ollama"):
        payload["llm_backend"] = body.llm_backend
    if not payload:
        return get_settings()
    # Tolak simpan bila backend groq diminta tapi tidak ada key mana pun.
    preview = clipsai.load_runtime_settings()
    preview.update(payload)
    need_key = preview.get("stt_backend") == "groq" or preview.get("llm_backend") == "groq"
    if need_key and not (preview.get("groq_api_key") or os.environ.get("GROQ_API_KEY")):
        raise HTTPException(
            400, "Backend 'groq' dipilih tapi API key kosong — isi API key Groq dulu."
        )
    clipsai.save_runtime_settings(payload)
    return get_settings()


# ==========================================
# Unified Config Endpoints (sekali jalan untuk semua settings)
# ==========================================

# Key yang benar-benar dibaca kode, per section. Dipakai GET/POST /config
# sebagai daftar tunggal (dir() tak bisa dipakai: proxy section RuntimeConfig
# punya __getattr__ lazy, jadi dir()-nya berisi method built-in, bukan key).
# Seksi "api" disimpan FLAT di settings_runtime.json (tanpa prefix) karena
# get_backend()/get_groq_key() membaca key flat "stt_backend"/"groq_api_key".
_SECTION_KEYS: Dict[str, List[str]] = {
    "api": ["groq_api_key", "stt_backend", "llm_backend"],
    "audio_processing": [
        "cleaning_chain", "enable_filler_removal",
        "vad_min_speech_duration", "vad_min_silence_duration",
        "vad_threshold_db", "vad_merge_gap", "silence_remove_min_duration",
        "whisper_word_logprob_min", "filler_words", "speech_edge_pad",
        "output_format", "output_bitrate",
        "auto_clip_min_duration", "auto_clip_max_duration",
    ],
    "video": ["yolo_conf", "video_preset", "video_crf", "speaker_layout_default"],
    "clips": ["min_viral_score", "max_auto_clips"],
}


def _get_effective_config() -> Dict[str, Any]:
    """Semua setelan efektif (runtime > yaml > default) — flat, untuk panel Settings."""
    flat: Dict[str, Any] = {
        "stt_backend": clipsai.get_backend("stt"),
        "llm_backend": clipsai.get_backend("llm"),
        "groq_api_key": clipsai.get_groq_key(),
    }
    for sec, keys in _SECTION_KEYS.items():
        if sec == "api":
            continue
        for key in keys:
            flat[f"{sec}.{key}"] = clipsai.get_cfg(f"{sec}.{key}")
    if flat["groq_api_key"]:
        flat["groq_api_key_masked"] = _mask_key(flat["groq_api_key"])
    return flat


def _section_effective(section: str) -> Dict[str, Any]:
    """Nilai efektif satu section (untuk response POST/GET config)."""
    if section == "api":
        key = clipsai.get_groq_key()
        return {
            "groq_api_key": key,
            "groq_api_key_masked": _mask_key(key) if key else "",
            "stt_backend": clipsai.get_backend("stt"),
            "llm_backend": clipsai.get_backend("llm"),
        }
    return {f"{section}.{k}": clipsai.get_cfg(f"{section}.{k}") for k in _SECTION_KEYS[section]}


class ConfigSectionUpdate(BaseModel):
    """Payload untuk update satu section config."""
    section: str  # api | audio_processing | video | clips | advanced
    values: Dict[str, Any]


@api.get("/config")
def get_config() -> Dict[str, Any]:
    """Semua config efektif (flat) untuk ditampilkan di Settings tabs."""
    return {
        "config": _get_effective_config(),
        "sections": list(_SECTION_KEYS.keys()),
    }


def _validate_section(section: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Validasi nilai per section. Return dict error jika ada, kosong jika OK.
    Key tak dikenal di section diabaikan di sini (ditolak di POST /config)."""
    errors = {}
    if section == "api":
        if "stt_backend" in values and values["stt_backend"] not in ("whisper", "groq"):
            errors["stt_backend"] = "Harus 'whisper' atau 'groq'"
        if "llm_backend" in values and values["llm_backend"] not in ("groq", "ollama"):
            errors["llm_backend"] = "Harus 'groq' atau 'ollama'"
        if "groq_api_key" in values and values["groq_api_key"]:
            if not str(values["groq_api_key"]).startswith("gsk_"):
                errors["groq_api_key"] = "Format key Groq tidak valid (harus awalan gsk_)"
        # Cross-check: groq backend but no key anywhere
        stt_b = values.get("stt_backend") or clipsai.get_backend("stt")
        llm_b = values.get("llm_backend") or clipsai.get_backend("llm")
        key = values.get("groq_api_key") or clipsai.get_groq_key()
        if (stt_b == "groq" or llm_b == "groq") and not key:
            errors["groq_api_key"] = "Backend groq dipilih tapi API key kosong"
    elif section == "audio_processing":
        # Range checks
        ranges = {
            "vad_threshold_db": (-60, -20),
            "vad_merge_gap": (0.05, 2.0),
            "silence_remove_min_duration": (0.1, 3.0),
            "whisper_word_logprob_min": (-2.0, 0.0),
            "speech_edge_pad": (0.0, 1.0),
            "vad_min_speech_duration": (0.01, 5.0),
            "vad_min_silence_duration": (0.01, 5.0),
        }
        for key, (lo, hi) in ranges.items():
            if key in values:
                try:
                    v = float(values[key])
                    if not (lo <= v <= hi):
                        errors[key] = f"Harus {lo}–{hi}"
                except (TypeError, ValueError):
                    errors[key] = "Harus angka"
        int_ranges = {
            "auto_clip_min_duration": (10, 300),
            "auto_clip_max_duration": (10, 600),
        }
        for key, (lo, hi) in int_ranges.items():
            if key in values:
                try:
                    v = int(values[key])
                    if not (lo <= v <= hi):
                        errors[key] = f"Harus {lo}–{hi} detik"
                except (TypeError, ValueError):
                    errors[key] = "Harus integer"
        if "enable_filler_removal" in values and not isinstance(values["enable_filler_removal"], bool):
            errors["enable_filler_removal"] = "Harus true/false"
        if "output_bitrate" in values and values["output_bitrate"] not in ("64k", "128k", "192k", "256k", "320k"):
            errors["output_bitrate"] = "Pilih 64k/128k/192k/256k/320k"
        if "output_format" in values and values["output_format"] not in ("mp3", "wav"):
            errors["output_format"] = "Harus 'mp3' atau 'wav'"
    elif section == "video":
        if "yolo_conf" in values:
            try:
                v = float(values["yolo_conf"])
                if not (0.05 <= v <= 0.9):
                    errors["yolo_conf"] = "Harus 0.05–0.9"
            except (TypeError, ValueError):
                errors["yolo_conf"] = "Harus angka"
        if "video_preset" in values and values["video_preset"] not in tuple(f"p{i}" for i in range(1, 8)):
            errors["video_preset"] = "Harus p1–p7"
        if "video_crf" in values:
            try:
                v = int(values["video_crf"])
                if not (18 <= v <= 28):
                    errors["video_crf"] = "Harus 18–28"
            except (TypeError, ValueError):
                errors["video_crf"] = "Harus integer"
        if "speaker_layout_default" in values and values["speaker_layout_default"] not in ("auto", "single", "split"):
            errors["speaker_layout_default"] = "Harus auto/single/split"
    elif section == "clips":
        if "min_viral_score" in values:
            try:
                v = float(values["min_viral_score"])
                if not (0.0 <= v <= 100.0):
                    errors["min_viral_score"] = "Harus 0–100"
            except (TypeError, ValueError):
                errors["min_viral_score"] = "Harus angka"
        if "max_auto_clips" in values:
            try:
                v = int(values["max_auto_clips"])
                if not (1 <= v <= 50):
                    errors["max_auto_clips"] = "Harus 1–50"
            except (TypeError, ValueError):
                errors["max_auto_clips"] = "Harus integer"
    return errors


@api.post("/config")
def update_config(body: ConfigSectionUpdate) -> Dict[str, Any]:
    """Update satu section config. Validasi, simpan ke runtime, reload, return effective."""
    section = body.section
    values = body.values
    
    if section not in _SECTION_KEYS:
        raise HTTPException(400, f"Section tidak valid: {section}")

    # Validasi
    errors = _validate_section(section, values)
    if errors:
        raise HTTPException(400, {"detail": "Validasi gagal", "errors": errors})
    
    # Tolak key tak dikenal di section (mencegah flat key yatim yang tak dibaca kode)
    unknown = set(values) - set(_SECTION_KEYS[section])
    if unknown:
        raise HTTPException(400, {"detail": "Key tidak dikenal",
                                   "errors": {k: "bukan bagian section ini" for k in unknown}})

    if section == "api":
        # Key api disimpan FLAT (dibaca get_groq_key()/get_backend()), tanpa prefix.
        if isinstance(values.get("groq_api_key"), str) and not values["groq_api_key"]:
            runtime = clipsai.load_runtime_settings()
            runtime.pop("groq_api_key", None)
            clipsai.save_runtime_settings(runtime)
        else:
            clipsai.save_runtime_settings(dict(values))
    else:
        if section == "audio_processing" and isinstance(values.get("filler_words"), str):
            values["filler_words"] = [w.strip().lower() for w in values["filler_words"].splitlines() if w.strip()]
        clipsai.save_runtime_settings({f"{section}.{k}": v for k, v in values.items()})

    clipsai.runtime_cfg.reload()
    clipsai.refresh_config_globals()  # konstanta modul ikut nilai baru, tanpa restart

    result = _section_effective(section)
    return {
        "ok": True,
        "section": section,
        "config": result,
        "message": f"Section '{section}' tersimpan & aktif untuk job berikutnya",
    }


@api.post("/config/reset")
def reset_config(section: Optional[str] = None) -> Dict[str, Any]:
    """Reset section ke default (hapus dari runtime settings) atau semua section."""
    if section:
        if section not in _SECTION_KEYS:
            raise HTTPException(400, "Section tidak valid")
        # Hapus flat keys dengan prefix section
        runtime = clipsai.load_runtime_settings()
        for k in [k for k in runtime if k.startswith(f"{section}.")]:
            runtime.pop(k, None)
        # Key api disimpan flat (tanpa prefix)
        if section == "api":
            for k in ("groq_api_key", "stt_backend", "llm_backend"):
                runtime.pop(k, None)
        clipsai.save_runtime_settings(runtime)
        clipsai.runtime_cfg.reload()
        clipsai.refresh_config_globals()
        return {"ok": True, "message": f"Section '{section}' direset ke default"}
    else:
        # Reset semua: hapus file runtime
        try:
            clipsai.RUNTIME_SETTINGS_PATH.unlink(missing_ok=True)
        except Exception:
            pass
        clipsai.runtime_cfg.reload()
        clipsai.refresh_config_globals()
        return {"ok": True, "message": "Semua config direset ke default (config.yaml)"}


@api.get("/config/export")
def export_config() -> StreamingResponse:
    """Export settings_runtime.json sebagai file download."""
    import io
    runtime = clipsai.load_runtime_settings()
    content = json.dumps(runtime, ensure_ascii=False, indent=2)
    buf = io.BytesIO(content.encode("utf-8"))
    return StreamingResponse(
        buf,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="settings_runtime.json"'},
    )


@api.post("/config/import")
async def import_config(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Import settings_runtime.json (replace)."""
    try:
        content = await file.read()
        data = json.loads(content.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON root harus object")
        clipsai.save_runtime_settings(data)
        clipsai.runtime_cfg.reload()
        clipsai.refresh_config_globals()
        return {"ok": True, "message": "Config di-import & aktif"}
    except Exception as e:
        raise HTTPException(400, f"Import gagal: {e}")


class CreateJobBody(BaseModel):
    url: Optional[str] = None
    duration_mode: Optional[str] = None
    content_type: str = "Lainnya"
    aspect_ratio: Optional[str] = None


def _start(source: str, duration_mode: str, content_type: str,
           aspect_ratio: str, speaker_mode: str, language: str = "id") -> str:
    # Judul auto: "<Tipe> — <tanggal jam>". Bisa di-rename dari halaman Hasil.
    auto_title = f"{content_type} — {time.strftime('%d %b %Y %H:%M')}"
    job = Job(
        id=uuid.uuid4().hex[:12], title=auto_title,
        content_type=content_type, aspect_ratio=aspect_ratio,
        language=language,
    )
    # Pesan folder job lebih dulu supaya meta awal bisa ditulis; pipeline akan
    # memakai folder ini juga (lewat job_id) bukan membuat folder baru.
    job.job_dir = str(clipsai.JOBS_DIR / f"{time.strftime('%Y%m%d_%H%M')}_{content_type}_{job.id}")
    # Slot GPU dipegang dari sini (bukan di dalam pipeline) supaya watchdog bisa
    # mencabutnya bila job macet; pipeline diberi job_id agar tidak mengambil lagi.
    if not clipsai._job_slot.acquire(job.id, timeout=1):
        raise HTTPException(
            status_code=429,
            detail="Server sedang memproses job lain. Coba lagi sebentar.",
        )
    with _JOBS_LOCK:
        JOBS[job.id] = job
    _write_meta_early(job)
    threading.Thread(
        target=_run_job,
        args=(job, source, duration_mode, content_type, aspect_ratio, speaker_mode),
        daemon=True,
    ).start()
    return job.id


@api.post("/jobs")
async def create_job(
    url: Optional[str] = Form(None),
    duration_mode: Optional[str] = Form(None),
    content_type: str = Form("Lainnya"),
    aspect_ratio: Optional[str] = Form(None),
    speaker_mode: str = Form("single"),
    language: str = Form("id"),
    file: Optional[UploadFile] = File(None),
) -> Dict[str, str]:
    """Mulai pipeline. Terima URL (Form) ATAU file upload (multipart)."""
    duration_mode = duration_mode or clipsai.DEFAULT_DURATION_PRESET
    aspect_ratio = aspect_ratio or clipsai.DEFAULT_ASPECT_RATIO
    if speaker_mode not in ("single", "split", "auto"):
        speaker_mode = "single"
    language = (language or "id").lower()
    if language not in ("id", "en", "ar"):
        language = "id"

    source: Optional[str] = None
    if file is not None:
        suffix = Path(file.filename or "video.mp4").suffix or ".mp4"
        dest = UPLOAD_DIR / f"{uuid.uuid4().hex}{suffix}"
        with dest.open("wb") as f:
            shutil.copyfileobj(file.file, f)
        source = str(dest)
    elif url:
        source = url.strip()

    if not source:
        raise HTTPException(status_code=400, detail="Butuh 'url' atau 'file'.")

    job_id = _start(source, duration_mode, content_type, aspect_ratio, speaker_mode, language)
    return {"job_id": job_id}


@api.get("/jobs/{job_id}")
def job_status(job_id: str) -> Dict[str, Any]:
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan.")
    return {
        "id": job.id,
        "status": job.status,
        "percent": job.percent,
        "desc": job.desc,
        "message": job.message,
        "error": job.error,
        "is_audio": job.is_audio,
    }


@api.get("/jobs/{job_id}/stream")
def job_stream(job_id: str) -> StreamingResponse:
    """Server-Sent Events: progress real-time untuk halaman Process."""
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan.")

    def event_gen():
        # snapshot awal (agar klien yang baru connect langsung dapat progress terkini)
        with job._cond:
            p0 = job.percent
            d0 = job.desc
        yield _sse({"type": "progress", "percent": p0, "desc": d0})
        cursor = 0
        while True:
            with job._cond:
                # tunggu sampai ada event baru atau job selesai
                while cursor >= len(job._events) and not job.finished:
                    if not job._cond.wait(timeout=30):
                        break  # timeout → keluar untuk kirim keep-alive
                pending = job._events[cursor:]
                cursor = len(job._events)
                done = job.finished
            if pending:
                for ev in pending:
                    yield _sse(ev)
            else:
                yield _sse({"type": "ping"})  # keep-alive
            if done and cursor >= len(job._events):
                break

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # cegah buffering di proxy (nginx dll.)
        },
    )


@api.get("/jobs/{job_id}/result")
def job_result(job_id: str) -> Dict[str, Any]:
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan.")
    if job.status == "error":
        raise HTTPException(status_code=500, detail=job.error or "Pipeline gagal.")
    if job.status != "done":
        raise HTTPException(status_code=409, detail=f"Job belum selesai (status: {job.status}).")
    # sembunyikan path lokal dari respons publik
    clips = [{k: v for k, v in c.items() if k != "_path"} for c in (job.result or [])]
    expires_at = None if job.saved else job.created_at + UNSAVED_TTL_SECONDS
    # Ketersediaan sumber → menentukan apakah re-render layout mungkin (butuh
    # source.mp4). Trim tidak butuh sumber (potong klip hasil langsung).
    d = _job_dir(job)
    source_file = (d / "source.mp4") if d else None
    source_available = bool(source_file and source_file.is_file())
    return {
        "message": job.message,
        "clips": clips,
        "source": {"available": source_available},
        "project": {
            "id": job.id,
            "title": job.title,
            "saved": job.saved,
            "created_at": job.created_at,
            "expires_at": expires_at,  # epoch detik; null jika sudah disave
        },
    }


class ClipPatch(BaseModel):
    title: Optional[str] = None
    caption: Optional[str] = None


@api.patch("/jobs/{job_id}/clips/{clip_id}")
def patch_clip(job_id: str, clip_id: int, body: ClipPatch) -> Dict[str, Any]:
    """Edit metadata satu klip (title/caption). Tidak render ulang video."""
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    match = next((c for c in job.result if c.get("id") == clip_id), None)
    if match is None:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    if body.title is not None:
        match["title"] = body.title
    if body.caption is not None:
        match["caption"] = body.caption
    _save_meta(job)  # persist edit ke disk
    return {k: v for k, v in match.items() if k != "_path"}


class ProjectPatch(BaseModel):
    title: Optional[str] = None
    saved: Optional[bool] = None


@api.get("/projects")
def list_projects() -> Dict[str, Any]:
    """Daftar semua project (job selesai) untuk halaman Project."""
    with _JOBS_LOCK:
        snapshot = list(JOBS.values())
    items = []
    for job in snapshot:
        if job.status != "done":
            continue
        items.append({
            "id": job.id,
            "title": job.title,
            "saved": job.saved,
            "created_at": job.created_at,
            "expires_at": None if job.saved else job.created_at + UNSAVED_TTL_SECONDS,
            "clip_count": len(job.result or []),
        })
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return {"projects": items}


@api.patch("/jobs/{job_id}")
def patch_project(job_id: str, body: ProjectPatch) -> Dict[str, Any]:
    """Rename project dan/atau tandai tersimpan (batal auto-hapus)."""
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Project tidak ditemukan.")
    if body.title is not None:
        job.title = body.title.strip() or job.title
    if body.saved is not None:
        job.saved = body.saved
    _save_meta(job)
    return {
        "id": job.id,
        "title": job.title,
        "saved": job.saved,
        "created_at": job.created_at,
        "expires_at": None if job.saved else job.created_at + UNSAVED_TTL_SECONDS,
    }


@api.get("/jobs/{job_id}/clips/{clip_id}/video")
def serve_clip(job_id: str, clip_id: int) -> FileResponse:
    """Sajikan video hasil berdasarkan job+clip id.

    Serve langsung dari _path yang tersimpan di job (bukan cari-cari nama file
    di seluruh folder) — nama file klip tidak unik antar-job, jadi pencarian
    global bisa keliru mengembalikan klip job lain.
    """
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    match = next((c for c in job.result if c.get("id") == clip_id), None)
    if match is None or not match.get("_path"):
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    path = Path(match["_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File video tidak ada di disk.")
    return FileResponse(str(path), media_type="video/mp4")


class TrimBody(BaseModel):
    # start/end dalam detik, RELATIF ke klip hasil saat ini (0 ≤ start < end ≤ durasi klip).
    start: float
    end: float


@api.post("/jobs/{job_id}/clips/{clip_id}/trim")
def trim_clip(job_id: str, clip_id: int, body: TrimBody) -> Dict[str, Any]:
    """Potong klip hasil secara langsung (buang awal/akhir) tanpa render ulang.

    Beda dari /recut: ini memotong FILE KLIP yang sudah jadi (cepat, tak butuh
    source.mp4, layout tak berubah). Metadata waktu (relatif sumber) ikut digeser
    supaya re-render layout via /recut tetap konsisten dengan rentang baru.
    """
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    clip = next((c for c in job.result if c.get("id") == clip_id), None)
    if clip is None or not clip.get("_path"):
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    clip_path = Path(clip["_path"])
    if not clip_path.is_file():
        raise HTTPException(status_code=404, detail="File klip tidak ada di disk.")

    start, end = body.start, body.end
    if start < 0 or end <= start:
        raise HTTPException(status_code=400, detail="Rentang trim tidak valid (0 ≤ start < end).")

    dur = clipsai.get_video_duration(str(clip_path))
    if dur and start >= dur:
        raise HTTPException(
            status_code=400,
            detail=f"start ({start:.1f}s) melebihi durasi klip ({dur:.1f}s).",
        )
    if dur and end > dur + 0.5:
        raise HTTPException(
            status_code=400,
            detail=f"end ({end:.1f}s) melebihi durasi klip ({dur:.1f}s).",
        )

    encoder = clipsai.get_video_encoder()
    d = _job_dir(job)
    with _RECUT_LOCK:
        tmp_dir = Path(tempfile.mkdtemp(prefix="trim_", dir=str(d) if d else None))
        out_path = tmp_dir / "out.mp4"
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-ss", str(start), "-i", str(clip_path),
                 "-to", str(end - start),
                 "-c:v", encoder, "-preset", "fast" if encoder == "libx264" else "p4",
                 "-c:a", "aac", str(out_path)],
                capture_output=True, check=True, timeout=300,
            )
            if not out_path.is_file() or out_path.stat().st_size == 0:
                raise HTTPException(status_code=500, detail="Trim gagal (output kosong).")
            # Pastikan output benar-benar berisi video (ffmpeg bisa exit 0 tapi
            # menulis file truncated/0-byte). Jangan timpa asli bila output rusak.
            dur_out = clipsai.get_video_duration(str(out_path))
            if dur_out is not None and dur_out <= 0:
                raise HTTPException(status_code=500, detail="Trim gagal (output tidak valid).")
            shutil.move(str(out_path), str(clip_path))  # timpa → URL /video tetap valid
        except subprocess.CalledProcessError as e:
            stderr = (e.stderr or b"").decode("utf-8", "ignore")[-500:]
            raise HTTPException(status_code=500, detail=f"ffmpeg gagal: {stderr}")
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=500, detail="ffmpeg timeout (>300s).")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # Geser metadata waktu (relatif sumber) agar recut layout tetap sinkron.
    old_start = clip.get("start_time")
    if old_start is not None:
        clip["start_time"] = float(old_start) + start
        clip["end_time"] = float(old_start) + end
    _save_meta(job)
    return {k: v for k, v in clip.items() if k != "_path"}


class RecutBody(BaseModel):
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    speaker_mode: Optional[str] = None


@api.post("/jobs/{job_id}/clips/{clip_id}/recut")
def recut_clip(job_id: str, clip_id: int, body: RecutBody) -> Dict[str, Any]:
    """Render ulang satu klip dengan trim baru dan/atau layout pembicara baru.

    Memotong ulang dari source.mp4 milik job lalu re-render lewat
    active_speaker.render_clip, menimpa file klip lama (nama sama → URL stabil).
    Butuh source.mp4 masih ada di folder job (hilang bila project sudah
    dibersihkan) → 409. Berat di GPU, jadi diserialkan lewat _RECUT_LOCK.
    """
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    clip = next((c for c in job.result if c.get("id") == clip_id), None)
    if clip is None or not clip.get("_path"):
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    d = _job_dir(job)
    source = (d / "source.mp4") if d else None
    if not source or not source.is_file():
        raise HTTPException(
            status_code=409,
            detail="Video sumber sudah dibersihkan; klip tidak bisa di-render ulang.",
        )

    # Nilai baru → fallback ke nilai klip saat ini kalau tak dikirim.
    start = body.start_time if body.start_time is not None else clip.get("start_time")
    end = body.end_time if body.end_time is not None else clip.get("end_time")
    mode = (body.speaker_mode or clip.get("speaker_mode") or "single").lower()
    if mode not in ("single", "split", "auto"):
        raise HTTPException(status_code=400, detail="speaker_mode tidak valid.")
    if start is None or end is None:
        raise HTTPException(status_code=400, detail="start_time/end_time wajib ada.")
    try:
        start, end = float(start), float(end)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="start_time/end_time bukan angka.")
    if start < 0 or end <= start:
        raise HTTPException(status_code=400, detail="Rentang trim tidak valid (0 ≤ start < end).")

    duration = clipsai.get_video_duration(str(source))
    if duration and end > duration + 0.5:
        raise HTTPException(
            status_code=400,
            detail=f"end_time ({end:.1f}s) melebihi durasi sumber ({duration:.1f}s).",
        )

    # Setelan render diturunkan dari preset job (sama seperti pipeline utama).
    target_w, target_h = clipsai.ASPECT_RATIOS.get(
        job.aspect_ratio, clipsai.ASPECT_RATIOS[clipsai.DEFAULT_ASPECT_RATIO]
    )
    profile = clipsai.CONTENT_PROFILES.get(
        job.content_type, clipsai.CONTENT_PROFILES["Lainnya"]
    )
    encoder = clipsai.get_video_encoder()
    final_path = Path(clip["_path"])

    from active_speaker import render_clip, render_lock

    with _RECUT_LOCK, render_lock:
        tmp_dir = Path(tempfile.mkdtemp(prefix="recut_", dir=str(d)))
        raw_path = tmp_dir / "raw.mp4"
        out_path = tmp_dir / "out.mp4"
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-ss", str(start), "-i", str(source),
                 "-to", str(end - start),
                 "-c:v", encoder, "-preset", "fast" if encoder == "libx264" else "p4",
                 "-c:a", "aac", str(raw_path)],
                capture_output=True, check=True, timeout=300,
            )
            ok = render_clip(
                str(raw_path), str(out_path), mode=mode,
                face_interval=profile["face_interval"],
                smoothing=profile["smoothing"],
                target_w=target_w, target_h=target_h,
            )
            if not ok or not out_path.is_file() or out_path.stat().st_size == 0:
                raise HTTPException(status_code=500, detail="Render ulang gagal (output kosong).")
            dur_out = clipsai.get_video_duration(str(out_path))
            if dur_out is not None and dur_out <= 0:
                raise HTTPException(status_code=500, detail="Render ulang gagal (output tidak valid).")
            # Timpa file klip lama (nama sama supaya URL /video tetap valid).
            shutil.move(str(out_path), str(final_path))
        except subprocess.CalledProcessError as e:
            stderr = (e.stderr or b"").decode("utf-8", "ignore")[-500:]
            raise HTTPException(status_code=500, detail=f"ffmpeg gagal: {stderr}")
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=500, detail="ffmpeg timeout (>300s).")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    clip["start_time"] = start
    clip["end_time"] = end
    clip["speaker_mode"] = mode
    _save_meta(job)
    return {k: v for k, v in clip.items() if k != "_path"}


def _sse(data: Dict[str, Any]) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


# ==========================================
# AUDIO MODE ENDPOINTS
# ==========================================

class AudioJobBody(BaseModel):
    url: Optional[str] = None
    duration_mode: Optional[str] = None
    content_type: str = "Lainnya"
    language: str = "id"


def _start_audio_job(source: str, duration_mode: str, content_type: str, language: str) -> str:
    """Mulai audio pipeline job."""
    auto_title = f"Audio {content_type} — {time.strftime('%d %b %Y %H:%M')}"
    job = Job(
        id=uuid.uuid4().hex[:12], title=auto_title,
        content_type=content_type, language=language, is_audio=True,
    )
    job.job_dir = str(clipsai.JOBS_DIR / f"{time.strftime('%Y%m%d_%H%M')}_audio_{content_type}_{job.id}")
    
    if not clipsai._job_slot.acquire(job.id, timeout=1):
        raise HTTPException(
            status_code=429,
            detail="Server sedang memproses job lain. Coba lagi sebentar.",
        )
    with _JOBS_LOCK:
        JOBS[job.id] = job
    _write_meta_early(job)
    threading.Thread(
        target=_run_audio_job,
        args=(job, source, duration_mode, content_type, language),
        daemon=True,
    ).start()
    return job.id


def _run_audio_job(job: Job, source: str, duration_mode: str, content_type: str, language: str) -> None:
    """Jalankan audio pipeline di thread terpisah."""
    job.status = "running"
    job.started_at = time.time()
    job.last_heartbeat = time.time()
    bridge = _ProgressBridge(job)
    
    try:
        message, result = clipsai.process_audio_pipeline(
            source, duration_mode, content_type,
            language=language, progress=bridge, job_id=job.id,
        )
        
        if not result:
            raise RuntimeError(message or "Audio pipeline tidak menghasilkan output.")
        
        # Serialize result for job storage
        serialized = {
            "master_audio": result.get("master_audio"),
            "master_duration": result.get("master_duration"),
            "full_transcript": result.get("full_transcript"),
            "full_transcript_file": result.get("full_transcript_file"),
            "word_timestamps_file": result.get("word_timestamps_file"),
            "auto_clips": [
                {k: v for k, v in c.items() if k not in ("transcript",)}  # transcript bisa besar
                for c in result.get("auto_clips", [])
            ],
            "job_dir": result.get("job_dir"),
            "content_type": result.get("content_type"),
            "duration_mode": result.get("duration_mode"),
            "language": result.get("language"),
        }
        
        job.result = [serialized]  # Store as single-item list for compatibility
        job.message = message
        job.status = "done"
        job.percent = 100.0
        job.finished_at = time.time()
        _save_meta(job)
        job.emit({"type": "done", "message": message, "count": len(result.get("auto_clips", []))})
        
    except Exception as e:
        job.error = str(e)
        job.status = "error"
        job.finished_at = time.time()
        # Cleanup
        try:
            src_path = Path(source)
            if src_path.is_file() and src_path.parent == UPLOAD_DIR:
                src_path.unlink(missing_ok=True)
        except Exception:
            pass
        try:
            d = _job_dir(job)
            if d and d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
        except Exception:
            pass
        _save_meta(job)
        job.emit({"type": "error", "error": str(e)})
    finally:
        clipsai._job_slot.force_release(job.id)
        job.finish()


@api.post("/jobs/audio")
async def create_audio_job(
    url: Optional[str] = Form(None),
    duration_mode: Optional[str] = Form(None),
    content_type: str = Form("Lainnya"),
    language: str = Form("id"),
    file: Optional[UploadFile] = File(None),
) -> Dict[str, str]:
    """Mulai audio processing job. Terima URL atau file upload."""
    duration_mode = duration_mode or clipsai.DEFAULT_DURATION_PRESET
    language = (language or "id").lower()
    if language not in ("id", "en", "ar"):
        language = "id"
    
    source: Optional[str] = None
    if file is not None:
        suffix = Path(file.filename or "audio.mp3").suffix or ".mp3"
        dest = UPLOAD_DIR / f"{uuid.uuid4().hex}{suffix}"
        with dest.open("wb") as f:
            shutil.copyfileobj(file.file, f)
        source = str(dest)
    elif url:
        source = url.strip()
    
    if not source:
        raise HTTPException(status_code=400, detail="Butuh 'url' atau 'file'.")
    
    job_id = _start_audio_job(source, duration_mode, content_type, language)
    return {"job_id": job_id}


@api.get("/jobs/audio/{job_id}/result")
def audio_job_result(job_id: str) -> Dict[str, Any]:
    """Ambil hasil audio job."""
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan.")
    if job.status == "error":
        raise HTTPException(status_code=500, detail=job.error or "Audio pipeline gagal.")
    if job.status != "done":
        raise HTTPException(status_code=409, detail=f"Job belum selesai (status: {job.status}).")
    
    result = job.result[0] if job.result else {}
    
    # Cek ketersediaan file
    d = _job_dir(job)
    master_audio = result.get("master_audio")
    master_available = bool(master_audio and Path(master_audio).is_file())
    
    auto_clips = result.get("auto_clips", [])
    for clip in auto_clips:
        clip["audio_url"] = f"/jobs/audio/{job_id}/clips/{clip['id']}/audio"
        clip["available"] = Path(clip["path"]).is_file() if clip.get("path") else False
    
    return {
        "message": job.message,
        "master_audio": {
            "path": master_audio,
            "url": f"/jobs/audio/{job_id}/master" if master_available else None,
            "duration": result.get("master_duration"),
            "available": master_available,
        },
        "full_transcript": result.get("full_transcript"),
        "full_transcript_file": result.get("full_transcript_file"),
        "word_timestamps_file": result.get("word_timestamps_file"),
        "auto_clips": auto_clips,
        "project": {
            "id": job.id,
            "title": job.title,
            "saved": job.saved,
            "created_at": job.created_at,
        },
    }


@api.get("/jobs/audio/{job_id}/master")
def serve_master_audio(job_id: str) -> FileResponse:
    """Sajikan master audio file."""
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    
    result = job.result[0]
    master_path = result.get("master_audio")
    if not master_path or not Path(master_path).is_file():
        raise HTTPException(status_code=404, detail="Master audio tidak ditemukan.")
    
    return FileResponse(str(master_path), media_type="audio/mpeg", filename="master_audio.mp3")


@api.get("/jobs/audio/{job_id}/clips/{clip_id}/audio")
def serve_clip_audio(job_id: str, clip_id: int) -> FileResponse:
    """Sajikan auto clip audio file."""
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    
    result = job.result[0]
    auto_clips = result.get("auto_clips", [])
    clip = next((c for c in auto_clips if c.get("id") == clip_id), None)
    if not clip or not clip.get("path") or not Path(clip["path"]).is_file():
        raise HTTPException(status_code=404, detail="Klip audio tidak ditemukan.")
    
    filename = Path(clip["path"]).name
    return FileResponse(str(clip["path"]), media_type="audio/mpeg", filename=filename)


class AudioTrimBody(BaseModel):
    # start/end dalam detik, RELATIF ke file sumber (master atau clip)
    start: float
    end: float
    source: str = "master"  # "master" atau "clip_{id}"
    label: Optional[str] = None  # Nama custom untuk output


@api.post("/jobs/audio/{job_id}/trim")
def trim_audio(job_id: str, body: AudioTrimBody) -> Dict[str, Any]:
    """Potong audio manual dari master audio atau auto clip.
    
    - source="master": potong dari master_audio.mp3
    - source="clip_N": potong dari auto clip ke-N
    
    Return path file hasil potongan."""
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    
    result = job.result[0]
    d = _job_dir(job)
    if not d:
        raise HTTPException(status_code=404, detail="Folder job tidak ditemukan.")
    
    # Tentukan file sumber
    if body.source == "master":
        source_path = result.get("master_audio")
        source_label = "master"
    elif body.source.startswith("clip_"):
        clip_idx = int(body.source.split("_")[1])
        auto_clips = result.get("auto_clips", [])
        clip = next((c for c in auto_clips if c.get("id") == clip_idx), None)
        if not clip:
            raise HTTPException(status_code=404, detail=f"Clip {clip_idx} tidak ditemukan.")
        source_path = clip.get("path")
        source_label = f"clip_{clip_idx}"
    else:
        raise HTTPException(status_code=400, detail="Source tidak valid. Gunakan 'master' atau 'clip_N'.")
    
    if not source_path or not Path(source_path).is_file():
        raise HTTPException(status_code=404, detail="File audio sumber tidak ditemukan.")
    
    start, end = body.start, body.end
    if start < 0 or end <= start:
        raise HTTPException(status_code=400, detail="Rentang trim tidak valid (0 ≤ start < end).")
    
    dur = clipsai.get_video_duration(source_path)
    if dur and start >= dur:
        raise HTTPException(status_code=400, detail=f"start ({start:.1f}s) melebihi durasi ({dur:.1f}s).")
    if dur and end > dur + 0.5:
        raise HTTPException(status_code=400, detail=f"end ({end:.1f}s) melebihi durasi ({dur:.1f}s).")
    
    # Output path
    trim_dir = d / "manual_trims"
    trim_dir.mkdir(exist_ok=True)
    
    label = body.label or f"trim_{int(time.time())}"
    safe_label = "".join(c for c in label if c.isalnum() or c in "._- ")[:50]
    out_path = trim_dir / f"{source_label}_{safe_label}.mp3"
    
    try:
        subprocess.run([
            "ffmpeg", "-y", "-ss", str(start), "-i", str(source_path),
            "-to", str(end - start),
            "-c:a", "libmp3lame", "-b:a", "192k",
            str(out_path)
        ], capture_output=True, check=True, timeout=60)
        
        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise HTTPException(status_code=500, detail="Trim gagal (output kosong).")
        
        # Generate transcript untuk potongan ini
        transcript = ""
        full_transcript = result.get("full_transcript", "")
        if full_transcript:
            if body.source == "master":
                transcript = clipsai._extract_transcript_segment(full_transcript, start, end)
            elif body.source.startswith("clip_"):
                clip_idx = int(body.source.split("_")[1])
                auto_clips = result.get("auto_clips", [])
                clip = next((c for c in auto_clips if c.get("id") == clip_idx), None)
                if clip:
                    clip_start = clip.get("start_time", 0.0)
                    # Transcript segment needs master timeline absolute times
                    transcript = clipsai._extract_transcript_segment(
                        full_transcript, clip_start + start, clip_start + end
                    )
        
        transcript_path = out_path.with_suffix(".txt")
        transcript_path.write_text(transcript, encoding='utf-8')
        
        return {
            "path": str(out_path),
            "url": f"/jobs/audio/{job_id}/trim/{out_path.name}",
            "transcript": transcript,
            "transcript_file": str(transcript_path),
            "start": start,
            "end": end,
            "duration": end - start,
            "source": body.source,
        }
        
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or b"").decode("utf-8", "ignore")[-500:]
        raise HTTPException(status_code=500, detail=f"ffmpeg gagal: {stderr}")
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=500, detail="ffmpeg timeout (>60s).")


@api.get("/jobs/audio/{job_id}/trim/{filename}")
def serve_trimmed_audio(job_id: str, filename: str) -> FileResponse:
    """Sajikan file audio hasil trim manual."""
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan.")
    
    d = _job_dir(job)
    if not d:
        raise HTTPException(status_code=404, detail="Folder job tidak ditemukan.")
    
    file_path = d / "manual_trims" / filename
    # Validasi: hanya izinkan filename tanpa path traversal
    filename = Path(filename).name
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="File tidak ditemukan.")
    
    return FileResponse(str(file_path), media_type="audio/mpeg", filename=filename)


class GenerateVideoBody(BaseModel):
    clip_id: int  # ID dari auto_clips
    aspect_ratio: Optional[str] = None
    speaker_mode: str = "auto"


def _load_time_map_intervals(path: str) -> Optional[List[list]]:
    """Baca time_map.json (hasil clean_audio_full).

    Return list interval [[start, end], ...] dalam koordinat source,
    atau None bila file hilang/invalid/identitas (artinya: tak ada
    pergeseran, timestamp master == source).
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        ivs = data.get("intervals") if isinstance(data, dict) else data
        if not isinstance(ivs, list) or not ivs:
            return None
        clean: List[list] = []
        for iv in ivs:
            if isinstance(iv, (list, tuple)) and len(iv) == 2:
                s, e = float(iv[0]), float(iv[1])
                if e > s:
                    clean.append([s, e])
        return clean or None
    except Exception:  # noqa: BLE001 — file corrupt = treat sebagai identitas
        return None


def _master_to_source_time(intervals: List[list], t: float) -> float:
    """Terjemahkan waktu master `t` ke koordinat source.

    Master adalah concat interval-interval source; t berjalan sekuensial
    melewati durasi kumulatif interval. t di luar total durasi master →
    dikembalikan apa adanya (clamp di ffmpeg).
    """
    pos = 0.0
    for s, e in intervals:
        length = e - s
        if t <= pos + length:
            return s + max(0.0, t - pos)
        pos += length
    return t


@api.post("/jobs/audio/{job_id}/generate-video")
def generate_video_from_audio(job_id: str, body: GenerateVideoBody) -> Dict[str, Any]:
    """Generate video on-demand dari auto clip audio.
    
    Mengambil rentang waktu dari auto clip, potong dari source.mp4 video asli,
    lalu render dengan face tracking."""
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    
    result = job.result[0]
    auto_clips = result.get("auto_clips", [])
    clip = next((c for c in auto_clips if c.get("id") == body.clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail=f"Clip {body.clip_id} tidak ditemukan.")
    
    # Butuh source.mp4 video asli
    d = _job_dir(job)
    if not d:
        raise HTTPException(status_code=404, detail="Folder job tidak ditemukan.")
    
    source_video = d / "source.mp4"
    if not source_video.is_file():
        raise HTTPException(
            status_code=409,
            detail="Video sumber (source.mp4) tidak tersedia. Hanya bisa generate video jika job asal dari URL/video file.",
        )
    
    start_time = clip.get("start_time")
    end_time = clip.get("end_time")
    if start_time is None or end_time is None:
        raise HTTPException(status_code=400, detail="Clip tidak memiliki timestamp.")
    
    # Timestamp clip ada di timeline MASTER (sudah tanpa gap bila cleaning
    # Tahap 2 aktif). Potong source.mp4 dengan terjemahan ke koordinat
    # source lewat time_map.json (jika tak ada → identitas = tak bergeser).
    time_map_file = result.get("time_map_file") or str(d / "time_map.json")
    intervals = _load_time_map_intervals(time_map_file)
    cut_start, cut_end = float(start_time), float(end_time)
    if intervals:
        cut_start = _master_to_source_time(intervals, cut_start)
        cut_end = _master_to_source_time(intervals, cut_end)
        if cut_end - cut_start < 1.0:
            # Terjemahan menghasilkan rentang aneh (mis. clip di luar total
            # durasi master) — pakai durasi clip sebagai fallback.
            cut_end = cut_start + (float(end_time) - float(start_time))
    
    # Aspect ratio
    aspect_ratio = body.aspect_ratio or job.aspect_ratio or clipsai.DEFAULT_ASPECT_RATIO
    target_w, target_h = clipsai.ASPECT_RATIOS.get(
        aspect_ratio, clipsai.ASPECT_RATIOS[clipsai.DEFAULT_ASPECT_RATIO]
    )
    
    # Profile untuk face tracking params
    profile = clipsai.CONTENT_PROFILES.get(
        job.content_type, clipsai.CONTENT_PROFILES["Lainnya"]
    )
    
    # Output path
    video_dir = d / "generated_videos"
    video_dir.mkdir(exist_ok=True)
    out_filename = f"clip_{body.clip_id}_video_{int(time.time())}.mp4"
    out_path = video_dir / out_filename
    
    # Cut raw clip dari source video
    with tempfile.TemporaryDirectory(dir=str(d)) as tmp_dir:
        raw_path = Path(tmp_dir) / "raw.mp4"
        try:
            encoder = clipsai.get_video_encoder()
            subprocess.run([
                "ffmpeg", "-y", "-ss", str(cut_start), "-i", str(source_video),
                "-to", str(cut_end - cut_start),
                "-c:v", encoder, "-preset", "fast" if encoder == "libx264" else "p4",
                "-c:a", "aac", str(raw_path)
            ], capture_output=True, check=True, timeout=300)
        except subprocess.CalledProcessError as e:
            stderr = (e.stderr or b"").decode("utf-8", "ignore")[-500:]
            raise HTTPException(status_code=500, detail=f"Potong video gagal: {stderr}")
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=500, detail="Potong video timeout.")
        
        # Render dengan face tracking
        from clipsai.active_speaker import render_clip, render_lock
        
        with render_lock:
            ok = render_clip(
                str(raw_path), str(out_path), mode=body.speaker_mode,
                face_interval=profile["face_interval"],
                smoothing=profile["smoothing"],
                target_w=target_w, target_h=target_h,
            )
    
    if not ok or not out_path.is_file():
        raise HTTPException(status_code=500, detail="Render video gagal.")
    
    return {
        "video_url": f"/jobs/audio/{job_id}/generated-video/{out_filename}",
        "filename": out_filename,
        "clip_id": body.clip_id,
        "title": clip.get("title"),
        "start_time": start_time,
        "end_time": end_time,
        # Koordinat sumber (post time-map) — dipakai bila perlu memotong ulang
        # source.mp4 manual di luar endpoint ini.
        "source_start_time": cut_start,
        "source_end_time": cut_end,
    }


@api.get("/jobs/audio/{job_id}/generated-video/{filename}")
def serve_generated_video(job_id: str, filename: str) -> FileResponse:
    """Sajikan video hasil generate on-demand."""
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan.")
    
    d = _job_dir(job)
    if not d:
        raise HTTPException(status_code=404, detail="Folder job tidak ditemukan.")
    
    file_path = d / "generated_videos" / filename
    # Validasi: hanya izinkan filename tanpa path traversal
    filename = Path(filename).name
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Video tidak ditemukan.")
    
    return FileResponse(str(file_path), media_type="video/mp4", filename=filename)


@api.get("/jobs/audio/{job_id}/word-timestamps")
def serve_word_timestamps(job_id: str):
    """Sajikan word timestamps JSON untuk waveform sync."""
    job = _get_job(job_id)
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Job/hasil tidak ditemukan.")
    
    result = job.result[0]
    wt_file = result.get("word_timestamps_file")
    if not wt_file or not Path(wt_file).is_file():
        raise HTTPException(status_code=404, detail="Word timestamps tidak ditemukan.")
    
    return FileResponse(str(wt_file), media_type="application/json", filename="word_timestamps.json")


@api.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@api.post("/_test_inject")
def _test_inject(job_id: str = "stuckjob01", idle: float = 99999) -> Dict[str, Any]:
    """SUNGGUHAN: suntik job running dengan heartbeat lama untuk menguji watchdog.

    Hanya untuk pengujian lokal; hapus endpoint ini sebelum produksi.
    """
    d = clipsai.JOBS_DIR / f"test_{job_id}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps({
        "id": job_id, "title": "Uji watchdog", "status": "running",
        "saved": False, "created_at": time.time(), "finished_at": None,
        "content_type": "Lainnya", "job_dir": str(d), "clips": [],
    }), encoding="utf-8")
    job = Job(id=job_id, title="Uji watchdog", status="running", job_dir=str(d))
    job.last_heartbeat = time.time() - idle
    with _JOBS_LOCK:
        JOBS[job_id] = job
    clipsai._job_slot.acquire(job_id, timeout=0.1)
    marked = _watchdog_sweep()
    st = JOBS.get(job_id)
    return {
        "marked": marked,
        "status": st.status if st else "gone",
        "slot_free": clipsai._job_slot.owner_of(job_id) is None,
        "error": (st.error if st else None),
    }
