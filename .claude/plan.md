# Rencana Perbaikan Sistem ClipSAI (berdasarkan prioritas)

Keputusan user: **(1)** simpan `source.mp4` + auto-cleanup, **(2)** Next.js jadi UI
utama, Gradio pensiun (legacy/dev-only, tak dikembangkan lagi).

Diurutkan dari **risiko-rendah / dampak-tinggi** ke berat. Tiap tahap berdiri
sendiri dan diverifikasi sebelum lanjut. Kalau waktu/energi habis, berhenti di
tahap mana pun tetap meninggalkan sistem yang utuh.

---

## Tahap A — Fondasi editor: simpan sumber + metadata (blocker utama)

Ini membuka SEMUA fitur editor per-klip ke depan (trim, ganti layout, recut).
Perubahan bersifat **aditif**; pipeline tetap jalan seperti sekarang.

1. `app.py` `process_clip_pipeline` — hapus `source.mp4` **hanya untuk file
   upload sementara**, TIDAK untuk job URL. Sumber job URL dibiarkan menetap di
   `job_dir/source.mp4` (blok `finally` di ~baris 1297-1304 disesuaikan).
2. `app.py` `final_results` (dict per klip) — tambah `start_time`, `end_time`,
   `speaker_mode` supaya editor punya nilai awal untuk trim/re-render.
3. `app.py` `_save_results_to_file` — ikut simpan 3 field baru itu.
4. `backend/api.py` `_save_meta` + `_load_jobs` + serialisasi `_run_job` —
   simpan & muat `start_time`/`end_time`/`speaker_mode` per klip, dan simpan
   nama file sumber di meta job (untuk recut).

**Retensi disk:** mekanisme cleanup sudah ada di dua tempat:
- `backend/api.py` `_cleanup_unsaved` (hapus folder job belum disave > TTL).
- `app.py` `_cleanup_old_jobs` (umur > `cache_max_age_hours`).
Karena sumber kini menetap, cukup pastikan cleanup ikut menghapus `source.mp4`
(otomatis, karena hapus seluruh folder job). Tidak perlu mekanisme baru.

**Verifikasi:** `python -m py_compile app.py backend/api.py`; jalankan 1 job
URL, cek `source.mp4` masih ada setelah selesai, dan job upload tidak menyisakan
file sementara nyasar.

---

## Tahap B — Endpoint recut per-klip (backend fitur editor)  ⏳ LANJUT SEKARANG

Scope recut (dikonfirmasi user): **trim (start/end) + layout pembicara
(speaker_mode single/split/auto)**.

Sudah ada dari sesi lalu di `backend/api.py`: field `content_type`+`aspect_ratio`
di Job (diisi `_start`, dipersist `_save_meta`/`_load_jobs`), dan `_RECUT_LOCK`.

### B0 — Fix lokasi sumber upload (temuan baru, prasyarat recut merata)
Sumber URL menetap di `job_dir/source.mp4` ✅, TAPI job **upload** memproses file
di `output_clips/_uploads/<hex>.mp4` — di LUAR job_dir. Akibatnya recut tak bisa
menemukannya, dan file itu tak ikut terhapus saat project dihapus (langgar
keputusan "hapus bareng project"). **Tanpa ubah `app.py`:** di `_run_job`,
setelah pipeline sukses, kalau job berasal dari upload → pindahkan file upload ke
`job_dir/source.mp4` (derivasi job_dir via `_job_dir(job)`). Simpan flag/asal di
Job. Hasil: satu path sumber untuk semua job, cleanup folder job menghapus semua.

### B1 — Endpoint recut
`POST /jobs/{id}/clips/{clip_id}/recut`, body JSON opsional:
`start_time`, `end_time`, `speaker_mode`. Alur (di dalam `_RECUT_LOCK`):
- Cari `source.mp4` via `_job_dir(job)`. Tak ada → **409** "sumber sudah dibersihkan".
- Validasi: `speaker_mode ∈ {single,split,auto}`; `0 ≤ start < end ≤ durasi`.
  Default ke nilai klip saat ini kalau field kosong.
- Derivasi `target_w/h` dari `clipsai.ASPECT_RATIOS[job.aspect_ratio]`,
  `face_interval`/`smoothing` dari `clipsai.CONTENT_PROFILES[job.content_type]`.
- ffmpeg cut (`-ss start -to (end-start)`, encoder `clipsai.get_video_encoder()`)
  → temp raw → `active_speaker.render_clip(raw, final, mode=speaker_mode, ...)`.
- Render ke temp lalu **timpa file klip lama** (nama sama → URL stabil), hapus raw.
- Update `job.result[clip]` (`start_time`/`end_time`/`speaker_mode`) + `_save_meta`.
- Sinkron (bukan thread) — lock sudah men-serialkan; kembalikan clip terbaru.

**Verifikasi:** `py_compile app.py backend/api.py`; curl recut pada job selesai,
cek file klip ter-render ulang + meta terupdate.

---

## Tahap C — Editor per-klip di UI (trim + ganti layout)

Halaman `frontend/app/editor/[jobId]/[clipId]/page.tsx` SUDAH ada (edit
judul/caption + placeholder 4b di ~baris 159-162). Lengkapi:

1. `lib/api.ts` — tambah `start_time`/`end_time`/`speaker_mode` ke type `Clip`;
   fungsi `recutClip(jobId, clipId, {start_time, end_time, speaker_mode})`.
2. Editor: ganti placeholder dengan panel recut — input trim start/end (nilai
   awal `clip.start_time`/`end_time`), pilih layout (single/split/auto), tombol
   "Render ulang". Saat proses: spinner + disable. Sukses → cache-bust URL video
   (`?v=<counter>`) supaya preview muat versi baru; state internal (bukan
   `Date.now()`).
3. `ClipCard` tak berubah (recut hanya di editor).

**Verifikasi:** `npx tsc --noEmit`; smoke test manual di editor.

---

## Tahap D — Efisiensi deteksi wajah (hilangkan deteksi ganda)

Mode `auto` sekarang mendeteksi wajah 2x: `count_speakers` (20 frame) lalu
`track_and_split`/`track_and_crop` deteksi ulang penuh. Untuk sekarang benar,
tapi boros GPU saat volume naik.

- `active_speaker.py` — `render_clip(mode="auto")` sudah memanggil
  `count_speakers` untuk memutуskan single vs split. Optimasi ringan: naikkan
  nilai guna hasil count (sudah dilakukan sesi ini). Deteksi penuh tetap perlu
  untuk tracking, jadi ini optimasi minor — dikerjakan HANYA jika Tahap A-C
  sudah stabil. Bisa di-skip tanpa efek fungsional.

---

## Tahap E — Gradio jadi legacy (keputusan UI)

Next.js = utama. Gradio TIDAK dihapus (masih berguna standalone/dev), tapi:
- Tambah catatan di header `app.py` bahwa UI Gradio = legacy, fitur baru masuk
  Next.js + `backend/api.py`.
- Tidak ada perubahan fungsional. Ini murni dokumentasi arah, nol risiko.
- **Tidak** membangun fitur baru apa pun di layer Gradio ke depan.

---

## Catatan lintas-tahap
- **`app.py` disentuh seminimal mungkin** dan hanya secara aditif (Tahap A).
  Tidak ada refactor besar / pemecahan file — itu risiko tinggi tanpa test
  suite, dan struktur section-comment yang ada sudah cukup terbaca.
- Verifikasi tiap tahap sebelum lanjut: `py_compile` untuk Python,
  `npx tsc --noEmit` untuk frontend.
- Restart uvicorn diperlukan setelah perubahan backend.
