# CLAUDE.md

Panduan untuk sesi Claude Code di repo ini. Bahasa proyek: Indonesia.

## Menjalankan

Dari **root project**:

```bash
pip install -r requirements.txt -r backend/requirements.txt   # satu langkah
uvicorn backend.api:api --reload --port 8000                   # backend API
python backend/app.py                                          # Gradio legacy (opsional)
cd frontend && npm run dev                                     # frontend :3000
```

Jangan jalankan `backend/app.py` untuk menguji API — itu membuka UI Gradio.

## Peta file

- `backend/app.py` — pipeline inti (STT → analisis LLM → potong → face tracking).
  Berisi juga UI Gradio di balik `if __name__ == "__main__"`.
- `backend/api.py` — wrapper FastAPI; job berbasis thread, progress via SSE.
- `backend/active_speaker.py` — tracking wajah YOLOv8 + crop.
- `frontend/` — Next.js; bicara ke backend lewat proxy `/api/*`.
- `config.yaml`, `.env`, `output_clips/`, `clipsai.log` → **root project**.

Detail lengkap: `docs/ARCHITECTURE.md`. Posisi kerja terkini & langkah
berikut: `docs/STATUS.md` — **baca di awal sesi baru**.

## Aturan path

- Aset tingkat-project (`config.yaml`, `.env`, `output_clips/`, log) berada di
  root. `app.py` memakai `PROJECT_ROOT = Path(__file__).resolve().parent.parent`.
  Jangan pakai `Path(__file__).parent` mentah untuk aset tersebut.
- `yolov8n-face.pt` ada di `backend/` (dibaca relatif ke file-nya sendiri).
- `api.py` menambahkan root **dan** `backend/` ke `sys.path` sebelum `import app`.

## Konvensi

- Komentar/docstring berbahasa Indonesia, ringkas, menjelaskan *kenapa*.
- Logika pipeline di `app.py` dianggap stabil; perubahan API/UI sebaiknya di
  `api.py` / `frontend/`, bukan menulis ulang pipeline.
- `*.pt` di-ignore git, tetapi `backend/yolov8n-face.pt` dilacak (rename) —
  jangan hapus dari index tanpa sengaja.

## Keputusan (satu baris — jangan perdebatkan ulang tanpa alasan baru)

- Chunking transkripsi paralel hanya di GPU; CPU fallback tetap serial
  (thread CPU rebutan GIL/inti) — `WHISPER_CPU_FALLBACK`, `WHISPER_MAX_WORKERS=4`.
- Faktor ETA statis (groq 0.2, whisper-GPU 0.4, whisper-CPU 1.8 × durasi + 4 mnt)
  — shortcut; kalibrasi ulang bila estimasi sering meleset.
- Watchdog: timeout 30 mnt atas `last_heartbeat`; ticker 25 dtk menjaga
  heartbeat di stage memblokir — jangan perkecil timeout, perbaiki heartbeat.
- VAD gap (Silero) menggantikan full-Whisper di cleaning; filler pakai model
  `tiny` terpisah hanya di segmen speech.

## Graphify (knowledge graph)

- Di awal sesi: bila ada commit kode setelah `graphify-out/graph.json`,
  jalankan `graphify update .` dulu (juga auto-harian jam 22:00).
- Eksplorasi ("siapa memanggil X?") → `graphify query "..."`;
  edit terarah → `grep`/`read` langsung.

## SOP 3 Alat (ponytail + graphify + caveman)

- **Ponytail** (plugin, selalu aktif): setiap perubahan kode = perubahan
  terkecil yang lengkap; tanpa abstraksi/opsi/boilerplate yang tak diminta.
- **Graphify**: aturan seksi atas tetap (update bila ada commit kode setelah
  `graphify-out/graph.json`; eksplorasi → `graphify query`; edit terarah → grep).
- **Caveman**: output tool/payload panjang (> ~50 baris) yang akan dibaca
  berulang → `caveman_compress` dulu sebelum masuk konteks; pulihkan aslinya
  via `caveman_retrieve` (handle dikembalikan saat compress). Output shell
  otomatis dipadatkan plugin `caveman-shrink` (aktif dari sesi OpenCode baru;
  uninstall: `caveman tools hooks uninstall opencode`).

## Verifikasi sebelum commit

```bash
python -c "import ast; [ast.parse(open(f,encoding='utf-8').read()) for f in ['backend/app.py','backend/api.py','backend/active_speaker.py']]"
cd frontend && npx tsc --noEmit
```

- Smoke test pipeline audio (butuh GPU + sampel `ea0a3749`, ~3–5 mnt):
  `python test_samples/test_stages.py`

## Git

- Branch default: `main` (kerja saat ini di `master`).
- Commit/push hanya bila diminta.
