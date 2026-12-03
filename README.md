# ClipSAI — AI-Powered Viral Clip Generator

> **Transform long videos into viral short clips automatically** — STT → LLM Analysis → Smart Cut → Face Tracking → Ready-to-post Reels/TikTok/Shorts

![ClipSAI Demo](docs/demo.gif)

---

## ✨ Fitur Utama

| Fitur | Deskripsi |
|-------|-----------|
| 🎯 **Auto Clip** | Whisper STT + LLM (Groq/Ollama) cari momen viral otomatis |
| 👁️ **Face Tracking** | YOLOv8-face + auto-reframe ke 9:16 (Reels/TikTok) / 16:9 (YouTube) |
| 🎙️ **Multi-Content** | Preset: Podcast, Dakwah, Review, Edukasi, Motivasi, Lainnya |
| ⚡ **GPU Accelerated** | CUDA (Whisper, YOLO) + NVENC (FFmpeg encode 3-5× lebih cepat) |
| 🌐 **Modern UI** | Next.js + Tailwind + TypeScript — dark mode, drag-drop, SSE progress |
| 🔧 **Editor Built-in** | Trim, recut, edit caption/title sebelum download |

---

## 🚀 Quick Start (Windows) — **Satu Klik**

### Opsi 1: Windows Launcher (`start.bat`)
Cukup **double-klik** file **`start.bat`** di folder root project. 
Script ini otomatis:
- ✅ Cek Python & Node.js
- ✅ Install dependensi (`pip` + `npm`) jika diperlukan
- ✅ Jalankan Backend (port 8000) & Frontend (port 3000)
- ✅ Menu interaktif untuk memilih mode (full, backend saja, frontend saja)

### Opsi 2: Manual (Dua Terminal)

**Terminal 1 — Backend:**
```bash
# Dari root project
pip install -r requirements.txt -r backend/requirements.txt
uvicorn backend.api:api --reload --port 8000
```

**Terminal 2 — Frontend:**
```bash
cd frontend
npm install
npm run dev
```

Lalu buka: **http://localhost:3000**

---

## 📋 Prasyarat Sistem

| Komponen | Minimum | Recommended |
|----------|---------|-------------|
| **OS** | Windows 10/11 | Windows 11 |
| **Python** | 3.10+ | 3.11/3.12 |
| **Node.js** | 18+ | 20 LTS |
| **RAM** | 16 GB | 32 GB+ |
| **GPU** | — | NVIDIA RTX 3060+ (8 GB VRAM) |
| **CUDA** | — | 12.1+ (driver 530+) |
| **Disk** | 10 GB free | SSD NVMe 50 GB+ |

> **Tanpa GPU** tetap jalan (CPU mode), tapi 5-10× lebih lambat. Whisper `medium` butuh ~6 GB VRAM, YOLOv8n-face butuh ~1 GB VRAM.

---

## ⚙️ Konfigurasi

Semua config di **root project**:

```yaml
# config.yaml — salin dari config.yaml.example
stt_backend: "whisper"        # whisper | groq
whisper_device: "cuda"        # cuda | cpu
whisper_compute_type: "float16"
whisper_model: "medium"

llm_backend: "groq"           # groq | ollama
groq_model: "openai/gpt-oss-120b"
ollama_model: "qwen2.5:14b"

encoder_prefer_nvenc: true    # auto NVENC kalau GPU NVIDIA
max_concurrent_jobs: 1        # slot GPU (1 aman untuk 8 GB VRAM)
```

```bash
# .env — salin dari .env.example
GROQ_API_KEY=gsk_xxxxxxxxxxxxx        # wajib kalau llm_backend: groq
OLLAMA_HOST=http://localhost:11434    # wajib kalau llm_backend: ollama
```

---

## 🎬 Cara Pakai

1. **Buka http://localhost:3000**
2. **Upload** video file atau paste **YouTube URL**
3. **Pilih preset:**
   - **Content Type:** Podcast / Dakwah / Review / Edukasi / Motivasi / Lainnya
   - **Durasi:** 30-60s / 60-90s / 90-120s / Custom
   - **Aspect:** 9:16 (Reels/TikTok) / 16:9 (YouTube) / 1:1 (Feed)
   - **Speaker:** Single (auto-reframe) / Split (multi-speaker) / Auto
4. **Klik "Proses"** → tunggu progress bar (STT → Analisis → Potong → Tracking)
5. **Hasil:** Gallery klip siap pakai — play, download, copy caption, edit trim
6. **Project tersimpan otomatis** → buka halaman "Projects" untuk kelola

---

## 🛠️ Troubleshooting

| Error | Solusi |
|-------|--------|
| `WinError 32` / file locked | Sudah diperbaiki (retry loop di `active_speaker.py`) |
| `yt-dlp: Failed to decrypt DPAPI` | YouTube butuh login. Gunakan `--cookies-from-browser chrome` di config atau upload file manual |
| `CUDA out of memory` | Turunkan `max_parallel_chunks: 1` di config.yaml, atau pakai `whisper_model: "small"` |
| `ModuleNotFoundError: fastapi/uvicorn` | Jalankan `pip install -r requirements.txt -r backend/requirements.txt` dari **root** |
| `config.yaml tidak ditemukan` | Pastikan file ada di root project (bukan di `backend/`) |
| Port 8000/3000 busy | Ganti port di `start.ps1` atau manual: `uvicorn ... --port 8001` + set `NEXT_PUBLIC_API_BASE=http://localhost:8001` |
| Ollama timeout | Tambah `ollama_timeout_seconds: 600` di config.yaml (default sudah 600s) |

---

## 📁 Struktur Project

```
ClipSAI/
├─ start.ps1                 # 🎯 LAUNCHER WINDOWS (klik 2× jalan)
├─ config.yaml               # Konfigurasi pipeline (WAJIB di root)
├─ .env                      # API keys (WAJIB di root)
├─ requirements.txt          # Python deps (root + backend)
├─ README.md                 # File ini
├─ output_clips/             # Hasil render (auto-created)
├─ clipsai.log               # Log runtime (auto-created)
├─ backend/
│  ├─ api.py                 # FastAPI server (SSE, jobs, recut)
│  ├─ app.py                 # Pipeline core (process_clip_pipeline)
│  ├─ active_speaker.py      # YOLOv8 face tracking + crop
│  ├─ yolov8n-face.pt        # Model face detection
│  └─ requirements.txt       # Extra deps (fastapi, uvicorn, etc)
├─ frontend/                 # Next.js App Router + Tailwind
│  ├─ app/                   # Pages: /, /process, /results, /projects
│  ├─ components/            # UI components
│  ├─ lib/api.ts             # API client (SSE, fetch)
│  └─ package.json
└─ docs/
   ├─ ARCHITECTURE.md        # Arsitektur detail
   └─ STATUS.md              # Progress lintas sesi
```

---

## 🔧 Verifikasi Build (Sebelum Commit/PR)

```bash
# Python syntax check
python -c "import ast; [ast.parse(open(f,encoding='utf-8').read()) for f in ['backend/app.py','backend/api.py','backend/active_speaker.py']]"

# TypeScript check
cd frontend && npx tsc --noEmit
```

---

## 📄 Lisensi

MIT License — bebas gunakan, modifikasi, distribusi.

---

## 🤝 Kontribusi

1. Fork repo
2. Buat branch: `git checkout -b fitur/awesome-fitur`
3. Commit: `git commit -m "Add awesome fitur"`
4. Push: `git push origin fitur/awesome-fitur`
5. Open Pull Request

---

## 🙏 Acknowledgments

- **Whisper** (OpenAI) — STT lokal
- **YOLOv8** (Ultralytics) — Face detection
- **faster-whisper** (SYSTRAN) — Whisper CTranslate2
- **Groq** / **Ollama** — LLM inference
- **FFmpeg** + **NVENC** — Video encoding
- **Next.js** + **Tailwind** + **FastAPI** — Stack modern

---

> **Butuh bantuan?** Buka [Issues](https://github.com/syech/ClipSAI/issues) atau cek `docs/STATUS.md` untuk progres development terkini.