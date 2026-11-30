# ClipSAI — Jalur B (SaaS Frontend) — Cara Menjalankan

Arsitektur baru memisahkan tampilan dari logika:

```
frontend/ (Next.js + React + Tailwind + TS)  ⇄  backend/api.py (FastAPI)  →  backend/app.py (pipeline lama, TIDAK diubah)
```

Gradio lama tetap utuh sebagai cadangan, tapi sekarang dijalankan lewat `python backend/app.py`.

## Struktur folder

```
ClipSAI/
├─ config.yaml          # konfigurasi pipeline (STT, LLM, encoder, dst.) — WAJIB di root
├─ .env                 # API key & secret (copy dari .env.example) — WAJIB di root
├─ requirements.txt     # dependency utama (gradio, torch, ultralytics, faster-whisper, dll.)
├─ README_devB.md
├─ output_clips/        # hasil render klip (dibuat saat runtime)
├─ clipsai.log          # log runtime (dibuat saat runtime)
├─ backend/
│  ├─ app.py            # pipeline Gradio lama (mesin utama pemrosesan)
│  ├─ api.py            # wrapper FastAPI untuk frontend Next.js
│  ├─ active_speaker.py # tracking wajah YOLO (auto-reframe speaker)
│  ├─ yolov8n-face.pt   # bobot model deteksi wajah
│  └─ requirements.txt  # tambahan khusus API (fastapi, uvicorn, python-multipart)
└─ frontend/            # aplikasi Next.js (npm)
```

Catatan: `config.yaml`, `.env`, `output_clips/`, dan `clipsai.log` **tetap di root project** — kode me-resolve path-nya relatif ke root, bukan ke folder `backend/`.

## Sekali saja (setup)

Install dependency backend — dari **root project** (cukup satu langkah, dua file requirements sekaligus):

```
pip install -r requirements.txt -r backend/requirements.txt
```

> Dependency berat (`torch`, `ultralytics`, `faster-whisper`) berukuran besar — instalasi pertama bisa memakan waktu cukup lama. Pengguna GPU pastikan versi `torch` yang terpasang sudah build CUDA (sesuai driver/CUDA di mesin), karena `pip install torch` default-nya bisa versi CPU.

Frontend — dari folder frontend:

```
cd frontend
npm install
```

## Menjalankan (dua terminal)

Terminal 1 — backend (dari **root project**, bukan dari dalam `backend/`):

```
uvicorn backend.api:api --reload --port 8000
```

Terminal 2 — frontend (dari folder frontend):

```
cd frontend
npm run dev
```

Lalu buka http://localhost:3000

### Gradio lama (cadangan)

Kalau ingin memakai UI Gradio lama, jalankan dari **root project**:

```
python backend/app.py
```

## Cek cepat backend hidup

http://localhost:8000/options  → harus balik JSON preset (content types, durasi, aspect ratio).

## Troubleshooting

- **`ModuleNotFoundError: No module named 'fastapi'` / `No module named 'uvicorn'`**
  Dependency API belum terpasang. Jalankan dari root project:
  ```
  pip install -r requirements.txt -r backend/requirements.txt
  ```

- **`ModuleNotFoundError: No module named 'app'`**
  Biasanya karena `uvicorn` dijalankan dari folder yang salah (mis. dari dalam `backend/`), atau hanya `backend/requirements.txt` yang ter-install. Jalankan `uvicorn backend.api:api ...` **dari root project**, dan pastikan `requirements.txt` root juga ter-install (bukan hanya yang di `backend/`).

- **`FileNotFoundError: config.yaml tidak ditemukan`**
  `config.yaml` harus tetap berada di **root project**. Kalau dipindah ke dalam `backend/`, kode tidak akan menemukannya.

- **`uvicorn: command not found`**
  Pakai lewat modul Python:
  ```
  python -m uvicorn backend.api:api --reload --port 8000
  ```

- **Port 8000 sudah dipakai**
  Ganti port backend, mis. `--port 8001`, lalu sesuaikan URL API di frontend lewat env `NEXT_PUBLIC_API_BASE` (mis. `http://localhost:8001`). Env ini dipakai `frontend/lib/api.ts` dan `frontend/next.config.mjs`.

## Status tahap

- [x] Tahap 0 — fondasi (FastAPI + Next.js scaffold, tema dark) — TERVERIFIKASI jalan
- [x] Tahap 1 — halaman Upload end-to-end (dropzone/URL → POST /jobs) — TERVERIFIKASI jalan
- [x] Tahap 2 — Settings + Process (stage bars + SSE debug log) — TERVERIFIKASI jalan
- [x] Tahap 3 — Hasil (grid gallery klip + download/copy caption)
- [x] Tahap 4a — Editor split-screen + edit title/caption (PATCH, tanpa render ulang)
- [x] Persistensi & project — meta.json per job, muat ulang saat startup, tahan restart
      - judul project otomatis (tipe + tanggal), bisa di-rename di halaman Hasil
      - tombol "Simpan Project" (saved=true) → batal auto-hapus
      - auto-hapus project belum disimpan >24 jam (cek saat startup + tiap jam)
      - halaman /projects (daftar project + sisa waktu)
- [x] Fix bug video ketuker — serve klip via /jobs/{id}/clips/{idx}/video (per-job),
      bukan rglob nama file global yang tak unik antar-job
- [x] Halaman Process dipusatkan (vertikal + horizontal)
- [x] Tahap 4b — Trim start/end + render ulang (endpoint /trim & /recut, editor satu tombol Terapkan)
- [x] STT = Whisper lokal (medium/cuda/float16). YouTube subtitle & Groq Whisper dimatikan
      via `stt_backend: "whisper"` + `try_youtube_subs_first: false`. Bahasa (id/en/ar) diteruskan.
- [x] Perbaikan: cleanup hormati project tersimpan; job gagal → status error (bukan "done");
      model Groq → `openai/gpt-oss-120b` (llama-3.3-70b kini Enterprise/404);
      cache transkrip per-bahasa; upload tak bocor saat job gagal; encoder auto-detect.

CATATAN: verifikasi build sebelum anggap final:
  python -c "import ast; ast.parse(open('backend/api.py',encoding='utf-8').read())"
  cd frontend && npx tsc --noEmit
