# Status Proyek & Catatan Lintas-Sesi

> **Baca ini dulu di awal sesi baru.** Tujuan dokumen: sesi baru tahu *di mana
> kita berhenti* tanpa user mengulang konteks. Perbarui bagian "Posisi terkini"
> dan "Langkah berikut" di akhir setiap sesi kerja.

Terakhir diperbarui: **2026-12-02**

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
  **sudah di-commit** di branch `master`.
- Catatan: perbaikan `PROJECT_ROOT` di `backend/app.py` & `_PROJECT_ROOT` di
  `backend/active_speaker.py` (resolve `.env`, `config.yaml`, `clipsai.log`,
  `output_clips/` ke root setelah relokasi) **sudah ada di working tree dan
  di-commit pada sesi 2026-12-02**. Sebelumnya STATUS salah menyebutnya
  "whitespace-only" — ternyata perubahan konten nyata yang wajib di-commit,
  karena tanpa itu checkout bersih mencari `config.yaml` di `backend/` dan gagal.
- **Temuan 2026-12-02:** `torch` terpasang build **CPU** (`2.15.0+cpu`,
  `torch.cuda.is_available() = False`) padahal ada RTX 3070. Akibatnya YOLOv8
  face tracking jalan di CPU (lambat); Whisper tetap CUDA karena lewat
  `ctranslate2`. Perbaikan: install ulang torch build CUDA (lihat langkah 3).
- Sisa folder job gagal/kosong di `output_clips/clips/` (`343cde24` kosong,
  `b11951ae` & `848d346a` cuma 1 file) + satu upload 171 MB di `_uploads/` —
  bisa dibersihkan kapan saja.
- **Isu terbuka (bukan blocker):** yt-dlp gagal download dari YouTube
  (`Failed to decrypt with DPAPI`, perlu cookies Edge / update yt-dlp; lihat
  `README_devB.md`). Tidak memblokir pipeline inti.

## Langkah berikut (prioritas, konkret untuk besok)

1. **Verifikasi end-to-end satu job** dari upload sampai galeri klip dengan
   Whisper CUDA — pastikan transkrip + potong + tracking jalan mulus.
   (Selesai 2026-12-02: 3 job sukses lewat `POST /jobs` pakai video 150s di
   `_uploads/`, semua menghasilkan 3 klip 1080×1920. `speaker_mode=auto`
   tercatat di masing-masing klip.)
2. **Tahap E (dokumentasi, nol risiko)** — tandai UI Gradio sebagai legacy di
   header `backend/app.py` (belum dilakukan).
2. **Tahap E (dokumentasi, nol risiko)** — tandai UI Gradio sebagai legacy di
   header `backend/app.py`.
3. **Install torch build CUDA** agar face tracking (YOLOv8) jalan di GPU,
   bukan CPU:
   ```bash
   pip install --force-reinstall torch torchvision --index-url https://download.pytorch.org/whl/cu121
   ```
   (sesuaikan `cu121` dengan driver/CUDA mesin). Verifikasi:
   `python -c "import torch; print(torch.cuda.is_available())"` → `True`.
   Setelah itu impor `active_speaker` harus tidak lagi mencetak
   "fallback ke CPU".
4. **Bug perbaikan 2026-12-02:** Whisper lokal runtime gagal dengan
   "cublas64_12.dll is not found" walaupun model sukses dimuat, karena
   ctranslate2 memuat DLL lewat LoadLibrary (abaikan `os.add_dll_directory`)
   dan `nvidia/*/bin` belum ada di Windows PATH. Fix di `backend/app.py`:
   tambah `nvidia/*/bin` ke `os.environ["PATH"]` sebelum `WhisperModel`.
   Verifikasi: log tidak boleh mencetak "Fallback ke CPU/int8" saat transkripsi.
5. **Tahap D (opsional)** — efisiensi deteksi wajah: mode `auto` saat ini
   mendeteksi wajah dua kali (`count_speakers` lalu `track_and_*`). Optimasi
   minor, aman ditinggalkan.
6. (Bila perlu download YouTube) update `yt-dlp` / pakai cookies Edge sesuai
   troubleshooting `README_devB.md`. Catatan: yt-dlp terpasang `2026.10.26`,
   masih kena `Failed to decrypt with DPAPI` pada percobaan pertama (lalu
   berhasil di retry) — bukan blocker.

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
