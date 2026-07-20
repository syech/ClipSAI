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
- [ ] Tahap 4b — Trim start/end + render ulang. BLOKIR: butuh perubahan aditif di app.py
      (1) ekspos start_time/end_time di final_results (app.py ~1261)
      (2) berhenti hapus source.mp4 saat job URL selesai (app.py ~1294) → sumber menetap di disk
      (3) endpoint POST /jobs/{id}/clips/{i}/recut (potong ulang + track_and_crop)

CATATAN: verifikasi build (python syntax check + tsc) belum dijalankan karena tool
eksekusi sempat kali tak tersedia. Jalankan sebelum anggap final:
  python -c "import ast; ast.parse(open('backend/api.py',encoding='utf-8').read())"
  cd frontend && npx tsc --noEmit
