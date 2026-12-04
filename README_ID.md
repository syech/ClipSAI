# ClipSAI Pro — Penghasil Klip Viral AI

ClipSAI adalah aplikasi berbasis AI yang menghasilkan klip viral dari file video atau audio. Aplikasi ini mendeteksi wajah, menghapus bunyi pengisi (filler), dan menghasilkan potongan klip yang dioptimalkan untuk platform media sosial.

## Fitur Utama

- **STT (Speech-to-Text)**: Transkripsi audio menggunakan Whisper (CPU fallback tanpa GPU)
- **Auto Clipping**: Deteksi klip viral berdasarkan skor viral dan durasi
- **Face Tracking**: Pelacakan wajah YOLOv8 untuk crop wajah
- **Multiple Backends**: Groq, Ollama, dan lainnya
- **Antarfa UI**: Indonesia (ID), English (EN), Arabic (AR - RTL)

## Struktur Aplikasi

```
root/
├── backend/         # Pipeline inti (STT → LLM → clipping → face tracking)
├── frontend/        # Antrian Next.js (UI + API proxy)
├── config.yaml      # Konfigurasi aplikasi (video, clips, dll)
├── .env             # Variabel lingkungan (API keys)
├── Dockerfile       # Konfigurasi Docker (frontend)
├── docker-compose.yml # Konfigurasi Docker Compose
└── README_ID.md     # Dokumentasi (bahasa Indonesia)
```

## Instalasi Lokal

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

Aplikasi akan tersedia di:
- **Frontend**: http://localhost:3000
- **Backend API**: http://localhost:8000

## Konfigurasi

### Settings UI

Akses pengaturan melalui tombol **⚙️ (ikon gear)** di halaman utama. Panel memiliki 5 tab:

1. **Tampilan** — Bahasa UI (ID/EN/AR), switch tampilan
2. **API & Backend** — Setting kunci API Groq/Ollama, backend STT/LLM
3. **Audio Processing** — VAD, penghasil pembantu, parameter filer
4. **Face & Video** — Konfidensi YOLO, preset video, CRF
5. **Klip Otomatis** — Skor viral minimal, maksimal klip otomatis

Semua perubahan diterapkan langsung tanpa perlu restart server (runtime settings store).

### Penyimpanan Runtime Settings

- Disimpan di `settings_runtime.json` (root project, tidak committed)
- Kunci API disimpan tanpa prefix (`groq_api_key`, `stt_backend`, `llm_backend`)
- Parameter lain disimpan sebagai `section.key` (misal: `audio_processing.vad_threshold_db`)
- Perubahan mengambil effect immediately via `POST /config` + `refresh_config_globals()`

### config.yaml

File konfigurasi utama yang trimmer pada bagian aktif:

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

## Endpoint API Penting

| Endpoint | Deskripsi |
|---|---|
| `GET /config` | Kembalikan konfigurasi efektif lengkap |
| `POST /config` | Simpan konfigurasi section (tanpa restart) |
| `POST /config/reset` | Reset section ke default yaml |
| `GET /options` | Daftar opsi preset untuk frontend |
| `POST /settings | Update kunci API (Groq) |

## Docker

Build dan jalankan:

```bash
docker compose up --build
```

Atau build manual:

```bash
# Frontend
docker build -t clipsai/frontend -f Dockerfile .

# Backend
docker build -t clipsai/backend -f Dockerfile.backend .
```

## Bahasa Antarmuka

- **EN**: English (default)
- **ID**: Bahasa Indonesia
- **AR**: العربية (Arabic, Right-to-Left)

Gunakan switcher di pojok kanan atas panel Settings untuk mengubah bahasa.