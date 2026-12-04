# ClipSAI Pro — AI Viral Clip Generator

**ClipSAI** is an AI-powered application that generates viral short clips from video or audio files. It detects faces, removes filler words/ums, and produces optimized clips for social media platforms like TikTok, Instagram Reels, and YouTube Shorts.

![ClipSAi Demo Banner](https://img.shields.io/badge/ClipSAI-Pro- purple?style=for-the-badge)
[![GitHub](https://img.shields.io/badge/GitHub-ClipSAI-181717?style=for-the-badge&logo=github)](https://github.com/syech/ClipSAI)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](https://opensource.org/licenses/MIT)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.104.1-009485?style=for-the-badge&logo=fastapi)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-14-000000?style=for-the-badge&logo=nextdotjs)](https://nextjs.org/)

## 📋 Table of Contents

- [Features](#features)
- [Installation](#installation)
- [Usage](#usage)
- [Settings](#settings)
- [API Endpoints](#api-endpoints)
- [Docker](#docker)
- [UI Languages](#ui-languages)

## ✨ Features

| Feature | Description |
|---------|-------------|
| **STT (Speech-to-Text)** | Transcribe audio using Whisper (CPU fallback without GPU) or Groq cloud |
| **Auto Clipping** | Detect viral clips based on score and duration thresholds |
| **Face Tracking** | YOLOv8 face detection for crop/picture-in-picture output |
| **Multiple Backends** | Groq, Ollama, and other STT/LLM providers |
| **Multi-language UI** | English (EN), Indonesian (ID), Arabic (AR - RTL) |
| **Runtime Config** | All settings change takes effect immediately — no server restart |

## 🚀 Installation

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

**App will be available at:**
- **Frontend**: http://localhost:3000
- **Backend API**: http://localhost:8000

## 🛠️ Usage

1. Open http://localhost:3000 in your browser
2. Upload an audio or video file, or paste a YouTube URL
3. Click **"Generate Clear Audio"** or **"Generate Viral Clips"**
4. Wait for processing — progress shown in real-time
5. Download your cleaned audio, full transcript, or auto-generated clips

## ⚙️ Settings

Access settings via the **⚙️ (gear icon)** button on the upload page. The modal contains 5 tabs:

1. **Appearance** — UI language (EN/ID/AR), light/dark mode
2. **API & Backend** — Groq API key, STT/LLM backend selection
3. **Audio** — VAD parameters, filler word removal, output format/bitrate
4. **Face & Video** — YOLO confidence, video preset, CRF quality
5. **Auto Clips** — Minimum viral clip score, maximum clips per job

**All changes apply immediately** to the next job — no restart needed.

### Runtime Settings Store

- Saved in `settings_runtime.json` (root project, not committed to git)
- API keys stored bare (`groq_api_key`, `stt_backend`, `llm_backend`)
- Other parameters as `section.key` (e.g., `audio_processing.vad_threshold_db`)
- Changes take effect immediately via `POST /config` + `refresh_config_globals()`

### config.yaml

Main configuration file with active sections:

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

## 🔌 API Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /config` | Return full effective configuration |
| `POST /config` | Save configuration section (no restart) |
| `POST /config/reset` | Reset section to yaml defaults |
| `GET /options` | List preset options for frontend |
| `POST /settings` | Update API keys (Groq) |

## 🐳 Docker

### Build and run

```bash
docker compose up --build
```

### Manual build

```bash
# Frontend
docker build -t clipsai/frontend -f Dockerfile .

# Backend
docker build -t clipsai/backend -f Dockerfile.backend .
```

## 🌐 UI Languages

- **EN**: English (default)
- **ID**: Bahasa Indonesia
- **AR**: العربية (Arabic, Right-to-Left)

Use the language switcher in the top-right corner of the Settings panel to change.

## 📦 Project Structure

```
root/
├── backend/          # Core pipeline (STT → LLM → clipping → face tracking)
├── frontend/         # Next.js UI + API proxy
├── config.yaml       # Application configuration
├── .env              # Environment variables (API keys)
├── Dockerfile        # Frontend Docker configuration
├── Dockerfile.backend # Backend Docker configuration
├── docker-compose.yml # Full stack compose
├── output_clips/     # Generated clips directory
├── output_audio/     # Generated audio directory
└── README.md         # This documentation
```

## 🙏 Acknowledgments

- [Whisper](https://github.com/openai/whisper) — speech-to-text
- [YOLOv8](https://github.com/ultralytics/yolov8) — face detection
- [FastAPI](https://fastapi.tiangolo.com/) — API framework
- [Next.js](https://nextjs.org/) — frontend framework
- [Groq](https://groq.com/) — fast LLM inference
- [Lucidicons](https://lucide.dev/) — icons