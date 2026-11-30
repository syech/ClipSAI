# ClipSAI

Ubah video panjang (podcast, ceramah, webinar) menjadi klip pendek vertikal
siap-upload — lengkap dengan transkrip, caption, dan face-tracking otomatis
supaya pembicara tetap di tengah frame.

Aplikasi ini punya **dua antarmuka** yang berbagi satu pipeline:

- **Frontend modern (Jalur B)** — Next.js + FastAPI, alur upload → proses → hasil → editor.
- **Gradio lama** — antarmuka satu halaman sebagai cadangan, tetap utuh.

## Fitur

- Sumber video dari **file upload** atau **URL** (YouTube via `yt-dlp`).
- Transkripsi **Whisper lokal** (GPU/CPU) — tanpa cloud, pilih bahasa ID/EN/AR.
- AI memilih segmen terbaik sesuai **tipe konten** dan **durasi target**.
- **Face tracking YOLOv8** + crop dinamis ke rasio vertikal (default 9:16).
- Galeri hasil: skor, alasan, caption; **editor** untuk trim & render ulang per klip.
- **Project tersimpan** — metadata per job (`meta.json`), tahan restart server.

## Stack

| Bagian    | Teknologi |
|-----------|-----------|
| Frontend  | Next.js 14, React 18, TypeScript, Tailwind CSS |
| Backend   | FastAPI + Uvicorn (wrapper), Gradio (legacy) |
| Pipeline  | faster-whisper, Ultralytics YOLOv8-face, ffmpeg, yt-dlp |
| LLM       | Ollama (lokal) atau Groq (cloud) — sesuai `config.yaml` |

## Mulai cepat

Butuh Python 3.10+ dan Node.js 18+.

```bash
# 1) Dependensi Python — dari root project, SATU langkah:
pip install -r requirements.txt -r backend/requirements.txt

# 2) Konfigurasi — salin contoh lalu isi seperlunya:
cp .env.example .env          # isi GROQ_API_KEY bila memakai Groq
#   config.yaml sudah ada di root; sunting bila perlu

# 3) Backend API — dari root project:
uvicorn backend.api:api --reload --port 8000

# 4) Frontend — terminal terpisah:
cd frontend
npm install
npm run dev
```

Buka **http://localhost:3000**. Cek backend hidup: **http://localhost:8000/options**.

Gradio lama (opsional), dari root project: `python backend/app.py`.

> Panduan rinci + troubleshooting ada di **[README_devB.md](README_devB.md)**.
> Arsitektur & peta kode ada di **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.
> Posisi kerja terkini & langkah berikut ada di **[docs/STATUS.md](docs/STATUS.md)**.

## Struktur singkat

```
ClipSAI/
├─ config.yaml            # konfigurasi utama (STT, LLM, render, ffmpeg)
├─ .env                   # kunci API (tidak di-commit)
├─ requirements.txt       # dependensi pipeline berat (torch, whisper, YOLO…)
├─ output_clips/          # hasil render, cache transkrip, upload sementara
├─ backend/               # pipeline + API
└─ frontend/              # aplikasi Next.js
```

## Catatan

- Dependensi berat (`torch`, `ultralytics`, `faster-whisper`) berukuran besar;
  instalasi pertama bisa lama. Pengguna GPU sebaiknya memakai build **CUDA torch**.
- `config.yaml`, `.env`, dan `output_clips/` selalu berada di **root project**,
  bukan di dalam `backend/`.
- `yolov8n-face.pt` wajib ada di `backend/` (model deteksi wajah).
