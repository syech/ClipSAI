# Fase 1 — UI Redesign + Dark Modern Theme

Fokus fase ini: **tampilan saja**. Tidak menyentuh pipeline, tidak menambah
fitur split-screen. Flow pemrosesan tetap seperti sekarang (satu tombol
generate). Tujuannya: dark modern theme yang clean, font rapi, dan halaman
hasil bergaya list (video kiri, detail kanan). Fase 2 (wizard + split-screen)
direncanakan terpisah setelah fase 1 kelihatan hasilnya.

## Konteks masalah yang sudah ditemukan
- Bug: `theme` & `css` sebelumnya dikirim ke `.launch()` (diabaikan Gradio),
  sudah dipindah ke `gr.Blocks()`. Inilah kenapa styling sebelumnya "tidak
  berubah". Ini prasyarat wajib agar semua styling fase 1 kelihatan.

## Perubahan yang akan dilakukan (semua di `app.py`)

### 1. Custom dark theme (bukan hanya CSS)
- Ganti `gr.themes.Soft(primary_hue="indigo")` menjadi `gr.themes.Base(...)`
  yang dikonfigurasi dark: `neutral_hue`, `primary_hue`, radius besar, font
  `Inter` via `gr.themes.GoogleFont("Inter")`.
- Set `.set(...)` untuk warna background gelap (body, block, input),
  border halus, dan warna teks terang.
- Tujuan: dasar dark yang konsisten, bukan tambal-sulam `!important`.

### 2. Rombak `custom_css`
- Palet dark: background `#0f1117`/`#161922`, panel `#1c2029`, aksen ungu
  `#8b5cf6`, teks `#e5e7eb`, border `rgba(255,255,255,0.08)`.
- Header banner: gradient ungu lebih halus, sudut lebih besar.
- `.panel`: kartu gelap dengan border tipis + shadow lembut.
- Font: import Inter, terapkan ke `.gradio-container`.
- Rapikan spacing, radius, dan hover state biar terasa modern.

### 3. Halaman Home — polish (struktur tetap)
- Header banner tetap, warna disesuaikan tema gelap.
- Dua kolom (Input / Status) dibungkus `.panel` (sudah ada), dipercantik.
- Tombol generate: full-width, gradient ungu.
- Tidak mengubah komponen input/logic — hanya penampilan.

### 4. Halaman Hasil Klip — layout LIST (sesuai keinginan)
Ubah dari grid kartu menjadi **list baris**: tiap klip satu baris,
- Kiri: video klip (porsi lebih kecil, ~scale 2)
- Kanan: badge skor viral (tier warna: hijau/oranye/abu), judul, alasan,
  caption editable, tombol Salin + Download, chip hashtag.
- Ini mendekati gaya vizard yang kamu sebут (video kiri, detail kanan).
- Reuse fungsi `_build_clip_card_updates` & `_clip_header_html` yang sudah
  ada; hanya susunan Row/Column-nya yang diubah kembali ke baris kiri-kanan
  dengan styling dark.

## Yang TIDAK berubah di fase ini
- Logika pipeline (`process_clip_pipeline`) — nol perubahan.
- Fitur speaker/split-screen — belum disentuh (Fase 2).
- Flow navigasi 2 halaman (Home + Hasil Klip via route) — tetap.
- Nama fungsi & signature backend — tetap, agar aman.

## Verifikasi
- `python -m py_compile app.py` harus lolos.
- Kamu jalankan `python app.py`, hard-refresh (Ctrl+Shift+R), cek:
  - Tema gelap tampil di kedua halaman.
  - Home terlihat clean & modern.
  - Setelah generate, Hasil Klip tampil sebagai list video-kiri/detail-kanan.

## Risiko
- Rendah. Murni presentational. Titik paling sensitif: jumlah output
  komponen di halaman Hasil harus tetap sinkron (6 update per klip + 1
  empty-state). Akan dijaga sama seperti sekarang.

## Setelah fase 1 disetujui & terlihat bagus
Lanjut rencana Fase 2 terpisah:
- Wizard multi-step (landing → detail+preview → proses → speaker → hasil)
- Pipeline split (download dipisah dari proses)
- Split-screen layout (2 org atas-bawah/kiri-kanan, 3-4 org grid,
  auto-detect jumlah wajah + koreksi manual, panel dipertahankan saat
  seseorang keluar frame, mode: auto-follow / split / auto)
