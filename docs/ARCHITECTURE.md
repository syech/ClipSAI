# Arsitektur ClipSAI

Dokumen ini menjelaskan bagaimana bagian-bagian sistem terhubung dan di mana
logika intinya berada. Baca ini sebelum menyentuh pipeline atau API.

## 1. Gambaran besar

```
┌────────────────────┐     /api/* (rewrite)      ┌──────────────────────┐
│  frontend/ (Next.js)│ ────────────────────────▶ │ backend/api.py       │
│  React + Tailwind   │      HTTP + SSE           │ FastAPI (wrapper)    │
└────────────────────┘                            └──────────┬───────────┘
                                                             │ import
                                              ┌──────────────▼───────────┐
                                              │ backend/app.py           │
                                              │ pipeline Gradio (asli)   │
                                              └──────────────┬───────────┘
                                                             │ import
                                              ┌──────────────▼───────────┐
                                              │ backend/active_speaker.py│
                                              │ YOLOv8 face tracking/crop│
                                              └──────────────────────────┘
```

- **`backend/app.py`** adalah pipeline lama yang **tidak diubah logikanya**. Ia
  memuat konfigurasi, menjalankan STT → analisis LLM → potong klip → face
  tracking, dan (bila dijalankan langsung) menampilkan UI Gradio.
- **`backend/api.py`** membungkus `app.py`: mengimpor `process_clip_pipeline`
  dan preset-nya, lalu menyajikannya sebagai REST API berbasis job (cocok untuk
  proses lama). Gradio **tidak** ikut ter-launch karena di `app.py` dijaga
  `if __name__ == "__main__"`.
- **`frontend/`** hanya berbicara dengan `api.py` lewat proxy `/api/*`.

## 2. Dua titik masuk

| Mode | Perintah (dari root) | UI |
|------|----------------------|----|
| Modern (Jalur B) | `uvicorn backend.api:api --reload --port 8000` | Next.js di `:3000` |
| Gradio legacy | `python backend/app.py` | Gradio di `:7860` (`app.server_port`) |

Keduanya memakai `config.yaml`, `.env`, dan `output_clips/` yang sama.

## 3. Aturan resolusi path (penting)

Semua file bersama berada di **root project**, satu level di atas `backend/`:

- `config.yaml`, `.env`, `clipsai.log`, `output_clips/`

`app.py` menetapkan:

```python
PROJECT_ROOT = Path(__file__).resolve().parent.parent
```

lalu memakai `PROJECT_ROOT` untuk `.env`, `config.yaml`, `output_clips/`, dan
log. `active_speaker.py` melakukan hal serupa untuk `config.yaml`. Model
`yolov8n-face.pt` dibaca relatif terhadap folder `backend/` (lokasinya sendiri).

> Jika menambah path baru, jangan pakai `Path(__file__).parent` mentah untuk
> aset tingkat-project — gunakan `PROJECT_ROOT`.

> **Catatan sesi baru:** lihat [`STATUS.md`](STATUS.md) untuk posisi kerja
> terkini dan langkah berikut, sebelum menebak dari git log.

### sys.path saat impor

`api.py` menambahkan **root** dan **`backend/`** ke `sys.path`, lalu
`import app`. Ini memastikan `import app` dan lazy `from active_speaker import
render_clip` (di dalam pipeline) selalu menemukan modul yang benar, terlepas
dari cara server dijalankan.

## 4. Alur pipeline (`process_clip_pipeline`)

```
 5%  Siapkan sumber  (unduh URL / pakai file upload → job_dir/source.mp4)
10%  Transkripsi      Whisper lokal | Groq | cache transkrip
25%  Analisis AI      LLM pilih segmen terbaik (tipe konten + durasi)
65%  Potong klip      ffmpeg paralel (cut_workers)
80%  Face tracking    YOLOv8 + crop ke rasio target, per klip
100% Selesai          hasil = daftar klip (judul, skor, alasan, caption, path)
```

Progress & log dialirkan ke frontend sebagai **event SSE** (`/jobs/{id}/stream`).

## 5. API (`backend/api.py`)

| Method | Path | Fungsi |
|--------|------|--------|
| GET | `/options` | Preset: content types, durasi, aspect ratio, default |
| GET | `/health` | Cek server hidup |
| POST | `/jobs` | Buat job (form: `url` atau `file`, + setelan) |
| GET | `/jobs/{id}` | Status job (persen, desc, log) |
| GET | `/jobs/{id}/stream` | SSE: event progress/log (append-only, tahan reconnect) |
| GET | `/jobs/{id}/result` | Hasil klip |
| PATCH | `/jobs/{id}` | Rename project / ubah `saved` |
| PATCH | `/jobs/{id}/clips/{clip_id}` | Edit judul/caption klip |
| GET | `/jobs/{id}/clips/{clip_id}/video` | Stream video klip (per-job, tidak tertukar) |
| POST | `/jobs/{id}/clips/{clip_id}/trim` | Potong klip hasil (tanpa render ulang) |
| POST | `/jobs/{id}/clips/{clip_id}/recut` | Render ulang dari `source.mp4` (layout/trim) |
| GET | `/projects` | Daftar project tersimpan |

CORS hanya mengizinkan `http://localhost:3000` dan `http://127.0.0.1:3000`.

## 6. State & persistensi

- **`JOBS`** — dict in-memory `id → Job`. `Job` menyimpan status, progress,
  log/event, hasil klip, dan metadata project.
- **`meta.json`** ditulis ke tiap folder job agar project bertahan lewat
  restart. Saat startup, folder job dipindai dan `Job` direkonstruksi.
- Project yang **belum disimpan** (`saved=false`) dihapus otomatis setelah
  `cache_max_age_hours` (default 24 jam); project tersimpan dipertahankan.
- **Lock**: `_JOBS_LOCK` (akses dict), `_RECUT_LOCK` (serialkan render ulang
  berat di GPU), dan semaphore job utama (`max_concurrent_jobs`).

## 7. Tata letak data (`output_clips/`)

```
output_clips/
├─ _uploads/                     # file upload sementara dari user
├─ _transcript_cache/            # cache transkrip per-bahasa
├─ _last_results.json            # hasil terakhir (Gradio legacy)
└─ clips/
   └─ <YYYYMMDD_HHMM>_<tipe>_<jobid8>/
      ├─ source.mp4              # sumber (dipakai recut)
      ├─ meta.json               # metadata project (persisten)
      ├─ full_transcript.txt     # transkrip lengkap
      ├─ clip_01_scoreNN.mp4     # klip hasil final
      └─ …                       # audio_extract.mp3, *_chunks/, yt_subs/ (sementara)
```

## 8. Frontend (`frontend/`)

| Route | Halaman |
|-------|---------|
| `/` | Upload (dropzone file / URL) |
| `/settings` | Tipe konten, durasi, rasio, mode speaker, bahasa |
| `/process/[jobId]` | Stage bar + log SSE |
| `/results/[jobId]` | Galeri klip, download, caption |
| `/editor/[jobId]/[clipId]` | Edit judul/caption, trim, render ulang |
| `/projects` | Daftar project + sisa waktu |

- `lib/api.ts` — klien API tipis; semua request lewat `/api/*`.
- `lib/store.ts` — state klien.
- `components/` — `Stepper`, `StageBars`, `ClipCard`, `TrimSlider`,
  `ProjectBar`, `CircularProgress`.
- Proxy: `next.config.mjs` mengarahkan `/api/*` → `NEXT_PUBLIC_API_BASE`
  (default `http://localhost:8000`).

## 9. Konfigurasi (`config.yaml`)

| Section | Isi |
|---------|-----|
| `ai` | STT (whisper/groq), bahasa, model Whisper, LLM (ollama/groq), token/retry |
| `app` | host/port Gradio, `output_dir`, batas durasi, concurrency, cache, auth |
| `video_processing` | resolusi target, rasio default, smoothing, deteksi wajah |
| `ffmpeg` | codec (`h264_nvenc` GPU / `libx264` CPU), preset, CRF, audio |

## 10. Catatan pemeliharaan

- Jangan menjalankan `backend/app.py` hanya untuk menguji API — itu membuka UI
  Gradio. Untuk backend, jalankan `uvicorn backend.api:api`.
- `*.pt` di-ignore git, tetapi `backend/yolov8n-face.pt` tetap dilacak (hasil
  rename). Jangan hapus dari index tanpa sengaja.
- Verifikasi cepat sebelum commit:
  ```bash
  python -c "import ast; [ast.parse(open(f,encoding='utf-8').read()) for f in ['backend/app.py','backend/api.py','backend/active_speaker.py']]"
  cd frontend && npx tsc --noEmit
  ```
