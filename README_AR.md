# ClipSAI Pro — Generator كليبات فيروسي بواسطة AI

**ClipSAi** هو تطبيق مدعوم بالذكاء الاصطناعي ينتج عنه فيديوهات كلبية من ملفات الفيديو أو الصوت. يقوم التطبيق باكتشاف الوجوه، حذف الأصوات الملء (filler)، وإنتاج لقطات مُحسّنة لمنصات التواصل الاجتماعي مثل TikTok, Instagram Reels, و YouTube Shorts.

![شريط علوي](https://img.shields.io/badge/ClipSAI-Pro- purple?style=for-the-badge)
[![GitHub](https://img.shields.io/badge/GitHub-ClipSAI-181717?style=for-the-badge&logo=github)](https://github.com/syech/ClipSAI)
[![лицензия MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](https://opensource.org/licenses/MIT)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.104.1-009485?style=for-the-badge&logo=fastapi)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-14-000000?style=for-the-badge&logo=nextdotjs)](https://nextjs.org/)

## 📋 جدول المحتويات

- [الميزات](#الميزات)
- [التثبيت](#التثبيت)
- [الاستخدام](#الاستخدام)
- [الإعدادات](#الإعدادات)
- [ endpoints API](#-endpoints-api)
- [Docker](#docker)
- [لغات الواجهة](#languages-واجهة-مستخدم)

## ✨ الميزات

| الميزة | الوصف |
|--------|---------|
| **STT (Speech-to-Text)** | تحويلSpeech إلى نص باستخدام Whisper (حلولallback للمعالجات بدون GPU) أو Groq cloud |
| **Auto Clipping** | كشف klip viral بناءً على الدرجة والمدة |
| **Face Tracking** | تتبع الوجوه YOLOv8 لقص الوجه / picture-in-picture |
| **Multiple Backends** | Groq, Ollama، وغيرها منProviders LLM |
| **واجهة مستخدم متعددة اللغات** | الإنجليزية (EN)، الإندونيسية (ID)، العربية (AR - RTL) |
| **إعدادات Runtime** | جميع الإعدادات تتغير فورًا — لا restart للخادم |

## 🚀 التثبيت

### الخلفن (Python + FastAPI)

```bash
cd backend
pip install -r requirements.txt -r ../requirements.txt
uvicorn backend.api:api --reload --port 8000
```

### الأمام (Next.js)

```bash
cd frontend
npm install
npm run dev
```

**التطبيق متاح في:**
- **الواجهة الأمامية**: http://localhost:3000
- **API الخلفي**: http://localhost:8000

## 🛠️ الاستخدام

1. افتح http://localhost:3000 في متصفحك
2. ارفع ملف صوت/فيديو، أو صق رابط YouTube
3. اضغط **"Generate Clear Audio"** أو **"Generate Viral Clips"**
4. انتظر المعالجة — يتم عرض التقدم في الوقت الحقيقي
5. حمّل audio النظيف، transcript كامل، أو klip otomatis

## ⚙️ الإعدادات

وصول للإعدادات عبر زر **⚙️ (رمز الترس)** على صفحة الرفع. اللوحة تحتوي على 5 تبويبات:

1. **العرض** — لغة الواجهة (EN/ID/AR)، الوضع light/dark
2. **API & Backend** — مفتاح API Groq، الخلفن STT/LLM
3. **Audio** — معايير VAD، إزالة filler، format/bitrate output
4. **Face & Video** — مدى_conf YOLO، preset video، جودة CRF
5. **Auto Clips** — الدرجة الفيروسية الدنيا، الحد الأقصى للكlip لكل job

**جميع التغييرات تُطبّق فوراً** على الج prochaine — لا restart ضروري.

### مستودع إعدادات Runtime

- يتم الحفظ في `settings_runtime.json` (جذر المشروع، ليس Commited)
- مفاتيح API مخزنة بدون بادئة (`groq_api_key`، `stt_backend`، `llm_backend`)
- البارامترات الأخرى كـ `section.key` (مثال: `audio_processing.vad_threshold_db`)
- التعديلات تأخذ effect فوراً عبر `POST /config` + `refresh_config_globals()`

### config.yaml

ملف الإعدادات الرئيسي مع الأقسام النشطة:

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

## 🔌 endpoints API

| endpoint | الوصف |
|----------|---------|
| `GET /config` | إرجاع الإعدادات الفعالة الكاملة |
| `POST /config` | حفظ إعدادات القسم (بدون إعادة تشغيل) |
| `POST /config/reset` | إعادة تعيين القسم إلى defaults yaml |
| `GET /options` | قائمة الخيارات preset للواجهة الأمامية |
| `POST /settings` | تحديث مفاتيح API (Groq) |

## 🐳 Docker

### بناء والتشغيل

```bash
docker compose up --build
```

### build يدوي

```bash
# Frontend
docker build -t clipsai/frontend -f Dockerfile .

# Backend
docker build -t clipsai/backend -f Dockerfile.backend .
```

## 🌐 لغات الواجهة

- **EN**: English (default)
- **ID**: Bahasa Indonesia
- **AR**: العربية (Right-to-Left)

استخدم switcher في الزاوية اليمنى العلوية من لوحة Settings لتغيير اللغة.

## 📦 هيكل المشروع

```
root/
├── backend/        # pipeline الأساسي (STT → LLM → القطع → تتبع الوجه)
├── frontend/       # واجهة Next.js (UI + proxy API)
├── config.yaml     # إعدادات التطبيق
├── .env           # مفاتيح API
├── Dockerfile      # إعدادات Docker (الواجهة الأمامية)
├── Dockerfile.backend # إعدادات Docker (الbackend)
├── docker-compose.yml # إعدادات Docker Compose
├── output_clips/   # مجلد klip الناتجة
├── output_audio/   # مجلد audio الناتجة
└── README_AR.md    # هذه الوثيقة
```

## 🙏 شكر وتقدير

- [Whisper](https://github.com/openai/whisper) — STT
- [YOLOv8](https://github.com/ultralytics/yolov8) — كشف الوجه
- [FastAPI](https://fastapi.tiangolo.com/) — إطار عمل API
- [Next.js](https://nextjs.org/) — إطار عمل الواجهة
- [Groq](https://groq.com/) — استنتاج LLM سريع
- [Lucidicons](https://lucide.dev/) — أيقونات