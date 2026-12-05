# Status Proyek & Catatan Lintas-Sesi

> **Baca ini dulu di awal sesi baru.** Tujuan dokumen: sesi baru tahu *di mana
> kita berhenti* tanpa user mengulang konteks. Perbarui bagian "Posisi terkini"
> dan "Langkah berikut" di akhir setiap sesi kerja.

Terakhir diperbarui: **2026-12-06**

## Posisi terkini (yang sudah selesai & terverifikasi)

Pipeline inti stabil: STT (Whisper lokal) → analisis LLM → potong klip →
face tracking YOLOv8. UI utama = Next.js (`frontend/`), Gradio = legacy.

**Keputusan STT/CUDA (malam ini, 2026-12-01):** jalur aktif = **Whisper lokal
GPU**. Dari `clipsai.log`: `Whisper model loaded (cuda/float16)` — model
`medium` jalan di CUDA tanpa fallback. `config.yaml` = `stt_backend: whisper`,
`whisper_device: cuda`, `whisper_compute_type: float16`, `try_youtube_subs_first:
false`. Jalur Groq Whisper tetap ada di kode sebagai opsi (`stt_backend: groq`)
tapi tidak dipakai. Fallback otomatis ke CPU/int8 tetap terpasang bila CUDA gagal.

Tahap yang **sudah selesai**:

- [x] Tahap 0–3 — fondasi FastAPI + Next.js, Upload, Settings, Process (SSE),
      Hasil (galeri klip).
- [x] Persistensi project — `meta.json` per job, tahan restart, auto-hapus
      project yang belum disimpan setelah TTL, halaman `/projects`.
- [x] Fix bug video ketuker antar-job (serve klip via `/jobs/{id}/clips/{cid}/video`).
- [x] **Tahap 4a** — Editor split-screen, edit judul/caption (PATCH, tanpa
      render ulang).
- [x] **Tahap 4b** — Trim & Recut:
      - `/trim` memotong file klip hasil langsung (cepat, tanpa sumber).
      - `/recut` render ulang dari `source.mp4` bila ganti layout pembicara
        (`single`/`split`/`auto`), bisa sekalian trim (satu render).
      - Editor punya tombol tunggal **"Terapkan"** yang otomatis memilih
        trim-saja vs recut.
      - `source.mp4` dipertahankan di `job_dir/` untuk recut; ikut terhapus saat
        project dihapus.
- [x] Whisper lokal (bahasa ID/EN/AR), auto-deteksi encoder (`h264_nvenc` GPU /
      `libx264` CPU), model Groq `openai/gpt-oss-120b`.

## Sedang berjalan / pekerjaan tak selesai

- Relokasi `app.py`/`active_speaker.py` ke `backend/`, `backend/api.py`,
  `.gitignore`, dan dokumen (`README.md`, `CLAUDE.md`, `docs/`, `.env.example`)
  **sudah di-commit** di branch `master` (377743f).
- Perbaikan `PROJECT_ROOT` di `backend/app.py` & `_PROJECT_ROOT` di
  `backend/active_speaker.py` **di-commit** (353e0d5): resolve `.env`,
  `config.yaml`, `clipsai.log`, `output_clips/` ke root setelah relokasi ke
  `backend/`. Tanpa ini checkout bersih gagal menemukan `config.yaml`.
- Whisper CUDA di Windows diperbaiki dan **di-commit** (c9cceed):
  `backend/app.py` mendaftarkan `nvidia/*/bin` (cublas64_12.dll, dll.) ke
  Windows PATH sebelum `WhisperModel` — ctranslate2 memuat DLL via
  `LoadLibrary` yang abaikan `os.add_dll_directory`. Fungsi `transcribe_local()`
  diekstrak agar fallback ke CPU/int8 dicek di runtime saat inferensi gagal.
  Verifikasi E2E: log tidak mencetak "Fallback ke CPU/int8"; 3 job sukses,
  masing-masing 3 klip 1080×1920, `speaker_mode=auto` tercatat.
- UI Gradio ditandai LEGACY di header docstring `backend/app.py` (tahap E).
- Folder job gagal/orphan (`343cde24`, `848d346a`, `b11951ae`) dibersihkan
  dari `output_clips/clips/`.
- Sisa upload 171 MB masih ada di `output_clips/_uploads/` (56aa4aee…mp4) —
  bisa dihapus bila tidak diperlukan lagi.

- [x] **Perbaikan Groq chunking (A+B+C) + terukur** (2026-12-03): job 35 menit
  yang sama (`1559e68e` vs baseline `075b84bb`). Analisis LLM **19,2 menit →
  6,1 menit (3,2×)**, dan **0 chunk jatuh ke Ollama** (baseline: 5/10 chunk).
  Perubahan:
  - `_GroqRateLimiter.acquire()` mengembalikan id reservasi; `reconcile()`
    mengganti prediksi dengan `usage` asli dari Groq (dulu reservasi
    over-estimate 1,66× tidak pernah dikoreksi → dua chunk paralel saling
    menolak di TPM 12k).
  - Reservasi output pakai `400 + 400×num_clips`, bukan plafon `max_tokens`.
  - `_estimate_tokens` dikalibrasi dari `prompt_tokens` asli (EMA 0,8/0,2),
    rasio awal 1,6 char/token bergerak otomatis.
  - `groq_rate_limit_max_wait_seconds: 30 → 70` (> jendela 60s). Dulu 30s
    membuat tiap chunk yang perlu tunggu ~60s langsung lempar ke Ollama
    (~4 menit/chunk); kini menunggu Groq (3–4 detik/chunk).
  Biaya tersisa: rate limiter tetap menunggu sisa jendela (~60s) per chunk
  karena reservasi terjadi sebelum respons; throughput aktual ~28,3k token
  per job. Total job 35 menit: 12,5 menit (transkripsi 222s, analisis 365s,
  cut+track 165s). Kualitas tidak berubah (10 klip, skor 91–94).
- [x] **E2E dengan tracking GPU lolos** (2026-12-03, job `71719078de20`):
  upload 171 detik, `speaker_mode=auto`, 3 klip 1080×1920 (32,5/35/33 detik),
  skor 92/91/88. Whisper `cuda/float16` tanpa fallback, NVENC terdeteksi,
  tanpa error. Waktu: transkripsi ~33 s, analisis ~3 s, cut+tracking ~23 s
  (total ~59 s). Benchmark YOLO: **102,6 fps (cuda) vs 46,8 fps (cpu)** →
  ~2,2× lebih cepat. Endpoint `/projects` & `/jobs/{id}/clips/{n}/video` OK.
  Catatan: `job_id` API ≠ `job_id` pipeline internal (cari folder lewat
  `meta.json`/`_path`, jangan cocokkan string ID).
- [x] **torch CUDA terpasang** (2026-12-03): `torch 2.14.1+cu126` +
  `torchvision 0.29.1+cu126` → `torch.cuda.is_available() = True`,
  RTX 3070 (sm_86) terdeteksi. YOLO terverifikasi di `cuda:0` (~34 MB VRAM
  saat inferensi), ctranslate2 tetap melihat 1 GPU (Whisper `float16` aman).
  Catatan: Python 3.13 **belum punya wheel `torch 2.15+cuXX`**, jadi versi
  diturunkan ke 2.14.1; jangan pakai `cu121` (tidak ada wheel cp313).
  ```bash
  pip install --force-reinstall torch==2.14.1 torchvision==0.29.1 \
    --index-url https://download.pytorch.org/whl/cu126
  ```
  Sisa peringatan pip (bukan blocker): `selenium` minta `typing_extensions~=4.14`,
  terpasang 4.16.

- [x] **Perbaikan race condition Windows (WinError 32)** (2026-12-04):
  ffmpeg `subprocess.run()` kembali sebelum OS melepas file handle.
  `raw_clip_X.mp4` terkunci saat `cv2.VideoCapture` dibuka.
  Solusi: retry loop (10×, 0.2s) di `track_and_crop()`, `_track_and_split()`,
  `count_speakers()` di `backend/active_speaker.py` sebelum proses face tracking.

- [x] **Fix bug `cap` not defined** (2026-12-04): `_track_and_crop()` mencoba
  `cap.read()` tanpa definisi `cap` (caller hanya buka untuk metadata).
  Tambah `cap = cv2.VideoCapture(input_video)` di dalam fungsi tersebut.

- [x] **Pipeline audio untuk rekaman panjang (hingga 2 jam)** (2026-12-06):
  - **Gap detection via Silero VAD** menggantikan full-Whisper di stage
    cleaning (5–10 mnt → < 2 dtk). Fallback energy threshold tetap ada.
  - **Filler word via model `tiny` terpisah** (`whisper_model_filler`,
    lazy-load, device/compute sama dengan model utama) — hanya berjalan di
    segmen speech, bukan audio penuh.
  - **Transkripsi paralel chunk** (`_transcribe_chunked`): audio > 5 mnt
    dipotong 5 mnt/chunk, 4 thread (`ThreadPoolExecutor`), di-stitch dengan
    offset. Hanya di GPU (`not WHISPER_CPU_FALLBACK`); CPU tetap serial.
    ctranslate2 thread-safe, tanpa lock. Terukur: 24 mnt → ~95 dtk (2341 kata).
  - **Sub-progress + ETA + heartbeat** (fix "stuck di 40%"):
    `clean_audio_full` & `transcribe_audio_full` menerima `progress_cb`
    (fraksi relatif); pipeline memetakan ke pita % (cleaning 20–38,
    transkripsi 40–58). `_heartbeat_ticker` (thread daemon, 25 dtk) menjaga
    `last_heartbeat` segar saat operasi memblokir (Groq upload, Whisper
    serial/paralel) → watchdog tak lagi mencabut job sehat di 40%.
    `Job` + `started_at`; `_ProgressBridge` menambah `eta_sec` (linear) ke
    event progress; frontend halaman Process menampilkan
    "sisa ±X · selesai ±HH:MM". Estimasi total di awal pipeline
    (faktor: groq 0.2, whisper-GPU 0.4, whisper-CPU 1.8 — shortcut statis).
  - Verifikasi: AST OK, `tsc --noEmit` OK, smoke test sampel 24 mnt
    (`ea0a3749`): sub-progress cleaning & 5 chunk berurutan muncul, ticker
    hidup (jeda >40s: tidak ada), word offsets dalam rentang durasi.
- **Isu terbuka (bukan blocker):** yt-dlp gagal download dari YouTube
  (`Failed to decrypt with DPAPI`, perlu cookies Edge / update yt-dlp; lihat
  `README_devB.md`). Tidak memblokir pipeline inti.

## Langkah berikut (prioritas, konkret)

1. Keandalan job (lihat diskusi 2026-12-03):
   - [x] heartbeat/timeout per tahap — watchdog memakai `last_heartbeat`
     (diperbarui tiap progress + `_heartbeat_ticker` 25 dtk di stage
     memblokir). Slot job macet dilepas; antrean tak tersandera.
   - job yang mati di tengah proses hilang total (meta.json hanya ditulis saat
     selesai) → tulis meta awal `status: running`, tandai `interrupted` saat boot.
   - `/recut` (lock sendiri) bisa jalan bersamaan dengan job utama di GPU yang
     sama → satukan lock.
3. Bottleneck GPU 8 GB: Whisper `medium` + YOLO + Ollama `qwen2.5:14b` (>8 GB,
   offload RAM) bisa rebutan GPU saat Groq kena rate-limit. Pertimbangkan
   Whisper `small` (perlu keputusan kualitas vs kecepatan).
4. Tahap D (opsional): deteksi wajah 2x di mode `auto`.
5. (Bila perlu YouTube) update yt-dlp / cookies Edge.

## Cara kerja di repo ini (ringkas)

Ikuti `CLAUDE.md` + `docs/ARCHITECTURE.md`. Poin yang sering terlewat:

- Aset tingkat-project (`config.yaml`, `.env`, `output_clips/`, log) ada di
  **root**, di-resolve lewat `PROJECT_ROOT = Path(__file__).resolve().parent.parent`.
- Jalankan backend dari root: `uvicorn backend.api:api --reload --port 8000`.
  Jangan jalankan `backend/app.py` untuk menguji API (itu membuka Gradio).
- Verifikasi sebelum commit:
  ```bash
  python -c "import ast; [ast.parse(open(f,encoding='utf-8').read()) for f in ['backend/app.py','backend/api.py','backend/active_speaker.py']]"
  cd frontend && npx tsc --noEmit
  ```

## Knowledge graph (graphify)

Graphify terpasang (`graphify` CLI v0.9.123, skill di Claude Code).
Graph proyek dibangun dengan:

```bash
graphify update .            # bangun/perbarui graphify-out/graph.json
graphify query "pertanyaan"  # tanya soal arsitektur/kode lewat graph
```

`graphify-out/` (hasil graph) sengaja di-`.gitignore` — bisa dibangun ulang.
Setelah banyak perubahan kode, jalankan `graphify update .` lagi agar graph
tidak basi.
