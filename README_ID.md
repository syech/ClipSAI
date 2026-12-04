# ClipSAI Pro — Penghasil Klip Viral AI

**ClipSAI** adalah aplikasi berbasis AI yang menghasilkan klip viral dari file video atau audio. Aplikasi ini mendeteksi wajah, menghapus bunyi pengisi (filler), dan menghasilkan potongan klip yang dioptimalkan untuk platform media sosial seperti TikTok, Instagram Reels, dan YouTube Shorts.

![Banner ClipSAI](https://img.shields.io/badge/ClipSAI-Pro- purple?style=for-the-badge)
[![GitHub](https://img.shields.io/badge/GitHub-ClipSAI-181717?style=for-the-badge&logo=github)](https://github.com/syech/ClipSAI)
[![Lisensi MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](https://opensource.org/licenses/MIT)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.104.1-009485?style=for-the-badge&logo=fastapi)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-14-000000?style=for-the-badge&logo=nextdotjs)](https://nextjs.org/)

## 📋 Isi

- [Fitur](#fitur)
- [Instalasi](#instalasi)
- [Penggunaan](#penggunaan)
- [Pengaturan](#pengaturan)
- [Endpoints API](#endpoints-api)
- [Docker](#docker)
- [Bahasa UI](#bahasa-ui)

## ✨ Fitur

| Fitur | Deskripsi |
|-------|-----------|
| **STT (Speech-to-Text)** | Transkripsi audio menggunakan Whisper (fallback CPU tanpa GPU) atau Groq cloud |
| **Auto Clipping** | Deteksi klip viral berdasarkan skor dan durasi |
| **Face Tracking** | Pelacakan wajah YOLOv8 untuk crop/picture-in-picture |
| **Multiple Backends** | Groq, Ollama, dan provider LLM lainnya |
| **Antarfa UI** | Inggris (EN), Indonesia (ID), Arab (AR - RTL) |
| **Konfigurasi Runtime** | Semua setting berubah langsung — tidak perlu restart server |

## 🚀 Instalasi

### Backend (Python + FastAPI)

```bash
cd backend
pip install -r requirements.txt -r ../requirements.txt
uvicorn backend.api:api --reload --port 8000
```

### Frontend (Next.js)

```bash
cd frontend
npm install
npm run dev
```

**Aplikasi tersedia di:**
- **Frontend**: http://localhost:3000
- **Backend API**: http://localhost:8000

## 🛠️ Penggunaan

1. Buka http://localhost:3000 di browser
2. Unggah file audio/video, atau tempel link YouTube
3. Klik **"Generate Clear Audio"** atau **"Generate Viral Clips"**
4. Tunggu proses — progress ditampilkan real-time
5. Download audio bersih, transcript lengkap, atau klip otomatis

## ⚙️ Pengaturan

Akses pengaturan melalui tombol **⚙️ (ikon gear)** di halaman unggah. Modal berisi 5 tab:

1. **Tampilan** — Bahasa UI (EN/ID/AR), mode light/dark
2. **API & Backend** — Kunci API Groq, pemilihan backend STT/LLM
3. **Audio** — Parameter VAD, penghasil filler, format/bitrate output
4. **Face & Video** — Konfidensi YOLO, preset video, kualitas CRF
5. **Auto Clips** — skor viral minimum, maksimal klip per job

**Semua perubahan langsung bekerja** pada job selanjutnya — tidak perlu restart.

### Penyimpanan Runtime Settings

- Disimpan di `settings_runtime.json` (root project, tidak committed ke git)
- Kunci API disimpan tanpa prefix (`groq_api_key`, `stt_backend`, `llm_backend`)
- Parameter lain sebagai `section.key` (misal: `audio_processing.vad_threshold_db`)
- Perubahan ambil effect immediately via `POST /config` + `refresh_config_globals()`

### config.yaml

File konfigurasi utama dengan section aktif:

```yaml
video:
  yolo_conf: 0.25
  speaker_layout_default: auto
  video_preset: p1
  video_crf: 22
clips:
  min_viral_score: 0
  max_auto_clips: 30
```

## 🔌 Endpoints API

| Endpoint | Deskripsi |
|----------|-----------|
| `GET /config` | Kembalikan konfigurasi efektif lengkap |
| `POST /config` | Simpan konfigurasi section (tanpa restart) |
| `POST /config/reset` | Reset section ke default yaml |
| `GET /options` | Daftar opsi preset untuk frontend |
| `POST /settings` | Update kunci API (Groq) |

## 🐳 Docker

### Build dan jalankan

```bash
docker compose up --build
```

### Build manual

```bash
# Frontend
docker build -t clipsai/frontend -f Dockerfile .

# Backend
docker build -t clipsai/backend -f Dockerfile.backend .
```

## 🌐 Bahasa UI

- **EN**: English (default)
- **ID**: Bahasa Indonesia
- **AR**: العربية (Arabic, Right-to-Left)

Gunakan switcher di pojok kanan atas panel Settings untuk mengubah bahasa.

## 📦 Struktur Proyek

```
root/
├── backend/         # Pipeline inti (STT → LLM → clipping → face tracking)
├── frontend/        # Antrian Next.js (UI + proxy API)
├── config.yaml      # Konfigurasi aplikasi
├── .env             # Variabel lingkungan (API keys)
├── Dockerfile       # Konfigurasi Docker (frontend)
├── Dockerfile.backend # Konfigurasi Docker (backend)
├── docker-compose.yml # Komposisi Docker lengkap
├── output_clips/    # Direktori klip yang dihasilkan
├── output_audio/    # Direktori audio yang dihasilkan
└── README_ID.md     # Dokumentasi ini
```

## 🙏 Pengakuan

- [Whisper](https://github.com/openai/whisper) — speech-to-text
- [YOLOv8](https://github.com/ultralytics/yolov8) — deteksi wajah
- [FastAPI](https://fastapi.tiangolo.com/) — framework API
- [Next.js](https://nextjs.org/) — framework frontend
- [Groq](https://groq.com/) — inferensi LLM yang cepat
- [Lucidicons](https://lucide.dev/) — ikon