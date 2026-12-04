# ClipSAI Pro — Generator كليبات فيروسي بواسطة AI

ClipSAI هو تطبيق مدعوم بالذكاء الاصطناعي ينتج عنه فيديوهات كلبية من ملفات الفيديو أو الصوت. يقوم التطبيق باكتشاف الوجوه، حذف الأصوات الملء ( filler )، وإنتاج لقطات مُحسّنة لمنصات التواصل الاجتماعي.

## الميزات الرئيسية

- **STT (Speech-to-Text)**: تحويلSpeech إلى نص باستخدام Whisper (حلولallback للمعالجات بدون GPU)
- **Auto Clipping**: كشف الكليبات الفيروسية بناءً على الدرجة والدة
- **Face Tracking**: تتبع الوجوه YOLOv8 لقص الوجه
- **Multiple Backends**: Groq، Ollama، وغيرها
- **واجهة مستخدم متعددة اللغات**: إندونيسيا (ID)، إنجليزية (EN)، العربية (AR - RTL)

## هيكل التطبيق

```
root/
├── backend/        # pipeline الأساسي (STT → LLM → القطع → تتبع الوجه)
├── frontend/       # واجهة Next.js (UI + proxy API)
├── config.yaml     # إعدادات التطبيق (فيديو، الكليبات، وما إلى ذلك)
├── .env           # مفاتيح API
├── Dockerfile      # إعدادات Docker (الواجهة الأمامية)
├── docker-compose.yml # إعدادات Docker Compose
└── README_AR.md    # الوثائق (باللغة العربية)
```

## التثبيت المحلي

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

التطبيق متاح في:
- **الواجهة الأمامية**: http://localhost:3000
- **API الخلفي**: http://localhost:8000

## التكوين

### واجهة Settings

الوصول إلى الإعدادات عبر زر **⚙️ (رمز الترس)** في الصفحة الرئيسية. اللوحة تحتوي على 5 تبويبات:

1. **العرض** — لغة واجهة (ID/EN/AR)، م-switch العرض
2. **API & Backend** — إعداد مفاتيح API Groq/Ollama، خلفية STT/LLM
3. **Audio Processing** — VAD، منشئ filled، 参数 filer
4. **Face & Video** — مدى_conf YOLO، preset الفيديو، CRF
5. **Clips التلقائي** — الدرجة الفيروسية الدنيا، الحد الأقصى للكليبات التلقائية

جميع التعديلات تُطبّق فوراً دون الحاجة لإعادة تشغيل السيرفر (runtime settings store).

### مستودع إعدادات Runtime

- يتم الحفظ في `settings_runtime.json` (جذر المشروع، ليس Commited)
- مفاتيح API مخزنة بدون بادئة (`groq_api_key`، `stt_backend`، `llm_backend`)
- البارامترات الأخرى مخزنة كـ `section.key` (مثال: `audio_processing.vad_threshold_db`)
- التعديلات تأخذ effect فوراً عبر `POST /config` + `refresh_config_globals()`

### config.yaml

ملف الإعدادات الرئيسي المختصر في الأقسام النشطة:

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

## نقاط نهاية API هامة

| endpoint | الوصف |
|---|---|
| `GET /config` | إرجاع الإعدادات الفعالة الكاملة |
| `POST /config` | حفظ إعدادات القسم (بدون إعادة تشغيل) |
| `POST /config/reset` | إعادة تعيين القسم إلىdefaults yaml |
| `GET /options` | قائمة الخيارات preset للواجهة الأمامية |
| `POST /settings | تحديث مفاتيح API (Groq) |

## Docker

بناء والتشغيل:

```bash
docker compose up --build
```

أو بناء يدوي:

```bash
# Frontend
docker build -t clipsai/frontend -f Dockerfile .

# Backend
docker build -t clipsai/backend -f Dockerfile.backend .
```

## لغات الواجهة

- **EN**: English (default)
- **ID**: Bahasa Indonesia
- **AR**: العربية (Right-to-Left)

استخدم switcher في الزاوية اليمنى العلوية من لوحة Settings لتغيير اللغة.