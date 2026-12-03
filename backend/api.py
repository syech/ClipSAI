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

# folder upload sementara untuk file video dari user
UPLOAD_DIR = clipsai.OUTPUT_DIR / "_uploads"
UPLOAD_DIR.mkdir(exist_ok=True, parents=True)

# Project yang belum disave dihapus otomatis setelah ambang ini.
UNSAVED_TTL_SECONDS = 24 * 60 * 60
_CLEANUP_INTERVAL = 60 * 60  # cek tiap jam


def _job_dir(job: Job) -> Optional[Path]:
    """Folder job pipeline diturunkan dari path klip pertama (parent-nya)."""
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
        "clips": [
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
        ],
    }
    try:
        (d / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as e:  # noqa: BLE001
        print(f"[meta] gagal simpan {job.id}: {e}", file=sys.stderr)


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
        job = Job(
            id=meta["id"],
            status=meta.get("status", "done"),
            title=meta.get("title", ""),
            created_at=meta.get("created_at", time.time()),
            saved=meta.get("saved", False),
            message=meta.get("message", ""),
            content_type=meta.get("content_type", "Lainnya"),
            aspect_ratio=meta.get("aspect_ratio"),
            language=meta.get("language", "id"),
            percent=100.0,
            finished=True,
            # Dipakai pemangkasan memori; meta lama tanpa field ini pakai
            # created_at supaya job hasil restart tetap bisa dipangkas.
            finished_at=meta.get("finished_at") or meta.get("created_at"),
        )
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
    _load_jobs()
    _cleanup_unsaved()  # sapu yang kadaluarsa saat boot
    threading.Thread(target=_cleanup_loop, daemon=True).start()


class _ProgressBridge:
    """Meniru antarmuka gr.Progress: dipanggil sebagai progress(fraction, desc=...).

    Setiap panggilan memperbarui state job dan mendorong event ke antrian SSE.
    """

    def __init__(self, job: Job):
        self.job = job

    def __call__(self, fraction: float = 0.0, desc: str = "", **_kwargs) -> None:
        self.job.percent = round(float(fraction) * 100, 1)
        if desc:
            self.job.desc = desc
            self.job.logs.append(desc)
        self.job.emit({
            "type": "progress",
            "percent": self.job.percent,
            "desc": self.job.desc,
            "log": desc,
        })

    # beberapa kode Gradio memakai progress.tqdm(...) — sediakan no-op yang aman
    def tqdm(self, iterable=None, *_a, **_k):
        return iterable if iterable is not None else []


def _run_job(job: Job, source: str, duration_mode: str,
             content_type: str, aspect_ratio: str, speaker_mode: str) -> None:
    """Dijalankan di thread terpisah: memanggil pipeline asli."""
    job.status = "running"
    bridge = _ProgressBridge(job)
    # Job upload: pindahkan file ke job_dir/source.mp4 SEBELUM pipeline berjalan,
    # supaya (a) recut menemukannya dan (b) kalau job gagal, file ikut terhapus
    # bersama folder job — dulu file tertinggal di UPLOAD_DIR selamanya.
    # Path lama dibiarkan sampai pipeline selesai karena pipeline membaca path itu.
    try:
        message, results = clipsai.process_clip_pipeline(
            source, duration_mode, content_type, aspect_ratio,
            speaker_mode=speaker_mode, language=job.language, progress=bridge,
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
            if d and d.is_dir() and not (d / "meta.json").exists():
                shutil.rmtree(d, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
        job.emit({"type": "error", "error": str(e)})
    finally:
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
        "defaults": {
            "duration": clipsai.DEFAULT_DURATION_PRESET,
            "aspect_ratio": clipsai.DEFAULT_ASPECT_RATIO,
            "content_type": "Lainnya",
        },
    }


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
    with _JOBS_LOCK:
        JOBS[job.id] = job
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

    from active_speaker import render_clip

    with _RECUT_LOCK:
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


@api.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}
