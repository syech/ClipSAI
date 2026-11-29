# ClipSAI — Jalur B (SaaS Frontend) — Cara Menjalankan

Arsitektur baru memisahkan tampilan dari logika:

```
frontend/ (Next.js + React + Tailwind + TS)  ⇄  backend/api.py (FastAPI)  →  app.py (pipeline lama, TIDAK diubah)
```

Gradio lama (`python app.py`) tetap utuh sebagai cadangan.

## Sekali saja (setup)

Backend — dari root project:

```
pip install -r backend/requirements.txt
```

Frontend — dari folder frontend:

```
cd frontend
npm install
```

## Menjalankan (dua terminal)

Terminal 1 — backend (dari root project):

```
uvicorn backend.api:api --reload --port 8000
```

Terminal 2 — frontend (dari folder frontend):

```
cd frontend
npm run dev
```

Lalu buka http://localhost:3000

## Cek cepat backend hidup

http://localhost:8000/options  → harus balik JSON preset (content types, durasi, aspect ratio).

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
