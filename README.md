# ClipSAI — AI-Powered Viral Clip & Audio Master Generator

> **Turn long videos and audio into viral short clips or a cleaned, gap-free "master audio"** — STT → LLM Analysis → Smart Cut → Face Tracking → ready-to-post Reels/TikTok/Shorts, plus a full transcript and on-demand video rendering for audio projects.

---

## ✨ Key Features

| Feature | Description |
|---------|-------------|
| 🎬 **Video Clipper** | Whisper STT + LLM (Groq/Ollama) finds viral moments automatically, then cuts 9:16 / 16:9 clips |
| 👁️ **Face Tracking** | YOLOv8-face auto-reframes speakers into 9:16 (Reels/TikTok) or 16:9 (YouTube) |
| 🎙️ **Audio Mode** | Audio/YouTube in → **cleaned master audio** (noise removed, gaps & filler sounds "eee"/"aaa" cut) + full transcript with word timestamps + auto viral clips (30–60 s) + manual trim + on-demand video rendering |
| 🧹 **Audio Cleaning** | 2-stage pipeline: (1) denoise + EBU R128 loudness normalization, (2) silence/gap removal + filler-word removal via word-level Whisper, with a time map so generated video stays in sync with the source |
| ✂️ **Trim & Recut** | Waveform-based trim editor on master audio and clips; export individual `.mp3` + `.txt` per trim (no ZIP) |
| ⚡ **GPU Accelerated** | CUDA (Whisper, YOLO) + NVENC (FFmpeg encode 3–5× faster) |
| 🌐 **Modern UI** | Next.js + Tailwind + TypeScript — dark mode, drag & drop, SSE live progress |

---

## 🚀 Quick Start (Windows) — **One Click**

### Option 1: Windows Launcher (`start.bat`)
Simply **double-click `start.bat`** in the project root. The script will:
- ✅ Check Python & Node.js
- ✅ Install dependencies (`pip` + `npm`) if needed
- ✅ Start the backend (port 8000) and frontend (port 3000)
- ✅ Interactive menu to choose a mode (full, backend only, frontend only)

### Option 2: Manual (Two Terminals)

**Terminal 1 — Backend:**
```bash
# From the project root
pip install -r requirements.txt -r backend/requirements.txt
uvicorn backend.api:api --reload --port 8000
```

**Terminal 2 — Frontend:**
```bash
cd frontend
npm install
npm run dev
```

Then open: **http://localhost:3000**

---

## 📋 System Requirements

| Component | Minimum | Recommended |
|-----------|---------|-------------|
| **OS** | Windows 10/11 | Windows 11 |
| **Python** | 3.10+ | 3.11 / 3.12 / 3.13 |
| **Node.js** | 18+ | 20 LTS |
| **RAM** | 16 GB | 32 GB+ |
| **GPU** | — | NVIDIA RTX 3060+ (8 GB VRAM) |
| **CUDA** | — | 12.1+ (driver 530+) |
| **Disk** | 10 GB free | 50 GB+ NVMe SSD |

> **No GPU?** It still runs in CPU mode, but 5–10× slower. Whisper `medium` needs ~6 GB VRAM; YOLOv8n-face needs ~1 GB VRAM.

---

## ⚙️ Configuration

All project-level config lives in the **project root**:

```yaml
# config.yaml
stt_backend: "whisper"        # whisper | groq
whisper_device: "cuda"        # cuda | cpu
whisper_compute_type: "float16"
whisper_model: "medium"

llm_backend: "groq"           # groq | ollama
groq_model: "openai/gpt-oss-120b"
ollama_model: "qwen2.5:14b"

encoder_prefer_nvenc: true    # auto NVENC when NVIDIA GPU is present
max_concurrent_jobs: 1        # GPU slot (1 is safe for 8 GB VRAM)

audio_processing:
  output_dir: "output_audio"
  # Stage 1 — denoise + loudness normalization, NO time shifting
  cleaning_chain: "afftdn=nr=10:nf=-25, loudnorm=I=-16:TP=-1.5:LRA=11,aformat=sample_fmts=s16:sample_rates=44100:channel_layouts=stereo"
  vad_threshold_db: -35
  vad_merge_gap: 0.3
  silence_remove_min_duration: 0.5   # gaps shorter than this are kept
  filler_words: ["eee", "ee", "aaa", "aa", "uh", "uhm", "ah", "eh", "hmm", "uhh", "umm", "err"]
  enable_filler_removal: true        # stage 2: remove gaps + filler words
```

```bash
# .env — copy from .env.example
GROQ_API_KEY=gsk_xxxxxxxxxxxxx        # required when llm_backend: groq
OLLAMA_HOST=http://localhost:11434    # required when llm_backend: ollama
```

---

## 🎬 How to Use

### Video Clipper Mode
1. **Open http://localhost:3000** and pick **Video Clipper**
2. **Upload** a video file or paste a **YouTube URL**
3. **Choose presets:**
   - **Content Type:** Podcast / Preaching (Dakwah) / Review / Education / Motivation / Other
   - **Duration:** 30–60 s / 60–90 s / 90–180 s / Mix / Auto
   - **Aspect:** 9:16 (Reels/TikTok) / 16:9 (YouTube) / 1:1 (Feed)
   - **Speaker:** Single (auto-reframe) / Split (multi-speaker) / Auto
4. **Click "Generate"** → watch live progress (STT → Analysis → Cut → Face Tracking)
5. **Results:** gallery of ready-to-post clips — play, download, copy captions, trim/re-edit
6. **Projects are saved automatically** → manage them on the "Projects" page

### Audio Mode
1. **Open http://localhost:3000** and pick **Audio Mode**
2. **Upload** an audio file (MP3, WAV, M4A, AAC) or a video file / YouTube URL — the audio track is extracted automatically
3. **Choose content type + language**, then **Generate Clear Audio**
4. **Results** (`/audio-results` page):
   - 🎧 **Master Audio** — full-length, background noise removed, silent gaps cut, filler sounds ("eee", "aaa", "uh"…) removed — waveform player with drag-to-trim
   - 📝 **Full Transcript** with word-level timestamps
   - 🎯 **Auto Viral Clips** (30–60 s) derived from the cleaned master, each trimmable in the waveform editor
   - **Manual Trims** — export any region as individual `.mp3` + `.txt` transcript
   - **Generate Video** — cut the original source video for any clip on demand (timestamps are converted back to the source timeline via the internal time map, so A/V stays in sync)

---

## 🛠️ Troubleshooting

| Error | Solution |
|-------|----------|
| `WinError 32` / file locked | Fixed (retry loop in `active_speaker.py`) |
| `yt-dlp: Failed to decrypt DPAPI` | YouTube needs login. Use browser cookies in yt-dlp config or upload the file manually |
| `CUDA out of memory` | Set `max_parallel_chunks: 1` in config.yaml, or use `whisper_model: "small"` |
| `ModuleNotFoundError: fastapi/uvicorn` | Run `pip install -r requirements.txt -r backend/requirements.txt` from the **root** |
| `config.yaml not found` | Make sure the file is in the project root (not in `backend/`) |
| Port 8000/3000 busy | Change the port in `start.bat` or manually: `uvicorn ... --port 8001` + set `NEXT_PUBLIC_API_BASE=http://localhost:8001` |
| Ollama timeout | Raise `ollama_timeout_seconds: 600` in config.yaml (default is 600 s) |

---

## 📁 Project Structure

```
ClipSAI/
├─ start.bat                 # 🎯 WINDOWS LAUNCHER (double-click)
├─ config.yaml               # Pipeline configuration (MUST be in root)
├─ .env                      # API keys (MUST be in root)
├─ requirements.txt          # Python deps (root + backend)
├─ README.md                 # This file
├─ output_clips/             # Video render output (auto-created)
├─ output_audio/             # Audio job output (auto-created)
├─ clipsai.log               # Runtime log (auto-created)
├─ backend/
│  ├─ api.py                 # FastAPI server (jobs, SSE, audio endpoints, video gen)
│  ├─ app.py                 # Pipeline core (video + audio pipelines)
│  ├─ active_speaker.py      # YOLOv8 face tracking + crop
│  ├─ yolov8n-face.pt        # Face detection model
│  └─ requirements.txt       # Extra deps (fastapi, uvicorn, etc.)
├─ frontend/                 # Next.js App Router + Tailwind
│  ├─ app/                   # Pages: /, /settings, /process, /audio-results, /projects
│  ├─ components/            # UI components (incl. WaveformTrim)
│  ├─ lib/api.ts             # API client (SSE, fetch)
│  └─ package.json
└─ docs/
   ├─ ARCHITECTURE.md        # Detailed architecture
   └─ STATUS.md              # Cross-session progress
```

---

## 🔧 Build Verification (Before Commit/PR)

```bash
# Python syntax check
python -c "import ast; [ast.parse(open(f,encoding='utf-8').read()) for f in ['backend/app.py','backend/api.py','backend/active_speaker.py']]"

# TypeScript check
cd frontend && npx tsc --noEmit
```

---

## 📄 License

MIT License — free to use, modify, and distribute.

---

## 🤝 Contributing

1. Fork the repo
2. Create a branch: `git checkout -b feat/awesome-feature`
3. Commit: `git commit -m "Add awesome feature"`
4. Push: `git push origin feat/awesome-feature`
5. Open a Pull Request

---

## 🙏 Acknowledgments

- **Whisper / faster-whisper** (OpenAI / SYSTRAN) — local STT
- **YOLOv8** (Ultralytics) — face detection
- **Groq / Ollama** — LLM inference
- **FFmpeg + NVENC** — audio/video encoding
- **WaveSurfer.js** — waveform trimming UI
- **Next.js + Tailwind + FastAPI** — modern full-stack

---

> **Need help?** Open an [Issue](https://github.com/syech/ClipSAI/issues) or check `docs/STATUS.md` for the latest development progress.
