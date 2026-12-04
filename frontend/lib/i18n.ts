"use client";
// i18n ringan tanpa dependency: dictionary 3 bahasa (id/en/ar) + persist
// localStorage. Bahasa AR memaksa direction RTL di <html>.
import { useCallback, useEffect, useState } from "react";

export type UILang = "id" | "en" | "ar";
const LS_KEY = "clipsai_ui_lang";

const DICT: Record<UILang, Record<string, string>> = {
  id: {
    ui_lang: "Bahasa UI",
    source_change: "Ganti",
    banner_stt_whisper: "Transkripsi: Whisper {m} ({d})",
    banner_stt_whisper_cpu:
      "Transkripsi: Whisper {m} (CPU) — lebih lambat dari GPU; untuk cloud pilih Groq di kartu API",
    banner_stt_groq: "Transkripsi: Groq (cloud) — cepat, butuh internet",
    lang_title_audio: "Bahasa Audio",
    lang_title_video: "Bahasa Video",
    lang_note: "Bahasa lisan — dipakai untuk transkripsi (Whisper lokal / Groq).",
    content_type: "Content Type",
    duration: "Target Duration",
    aspect: "Aspect Ratio",
    speaker: "Layout Pembicara",
    sp_auto: "Otomatis (disarankan)",
    sp_auto_d: "Deteksi jumlah wajah tiap klip, pilih layout sendiri",
    sp_single: "Single (auto-follow)",
    sp_single_d: "Kamera mengikuti orang yang sedang bicara",
    sp_split: "Split-screen",
    sp_split_d: "Semua pembicara tampil bersamaan (podcast/interview)",
    audio_title: "Mode Audio",
    audio_note:
      "Output: Master Audio bersih + Transkrip penuh + Klip otomatis (60-180 detik). Aspect ratio & layout pembicara tidak berlaku untuk audio.",
    output_audio: "Output Audio",
    out_master: "Master Audio (Full Clear Audio)",
    out_transcript: "Transkrip Lengkap (word-level timestamps)",
    out_auto_clips: "Auto Clips (Viral Highlights)",
    out_trim: "Manual Trim (Master & Auto Clips)",
    out_video: "On-Demand Video Generation",
    btn_start: "GENERATE CLEAR AUDIO",
    btn_start_video: "GENERATE VIRAL CLIPS",
    btn_starting: "Memulai...",
    err_start: "Gagal memulai",
    err_options: "Gagal memuat opsi",
    api_title: "API & Backend",
    api_note: "Pakai API key Groq Anda sendiri — langsung aktif, tanpa restart.",
    stt_label: "Transkripsi (STT)",
    opt_whisper: "Whisper (lokal)",
    opt_groq_cloud: "Groq (cloud)",
    opt_ollama: "Ollama (lokal)",
    llm_label: "Analisis (LLM)",
    key_label: "API Key Groq",
    key_ph: "Tempel key Anda (gsk_...)",
    key_hint: "Key disimpan hanya di komputer ini (settings_runtime.json).",
    key_none: "Belum ada key (memakai .env bila ada)",
    status_stt: "STT aktif:",
    status_llm: "LLM aktif:",
    save: "Simpan",
    saving: "Menyimpan...",
    saved_ok: "Tersimpan",
    err_save: "Gagal menyimpan setelan",
    start_upload: "Mulai dari Upload",
  },
  en: {
    ui_lang: "UI Language",
    source_change: "Change",
    banner_stt_whisper: "Transcription: Whisper {m} ({d})",
    banner_stt_whisper_cpu:
      "Transcription: Whisper {m} (CPU) — slower than GPU; pick Groq in the API card for cloud",
    banner_stt_groq: "Transcription: Groq (cloud) — fast, needs internet",
    lang_title: "Audio Language",
    lang_note: "Spoken language — used for transcription (local Whisper / Groq).",
    content_type: "Content Type",
    duration: "Target Duration",
    aspect: "Aspect Ratio",
    speaker: "Speaker Layout",
    sp_auto: "Auto (recommended)",
    sp_auto_d: "Detects faces per clip, picks the layout itself",
    sp_single: "Single (auto-follow)",
    sp_single_d: "Camera follows the person speaking",
    sp_split: "Split-screen",
    sp_split_d: "All speakers shown together (podcast/interview)",
    audio_title: "Audio Mode",
    audio_note:
      "Output: clean Master Audio + full transcript + auto clips (60-180s). Aspect ratio & speaker layout do not apply to audio.",
    output_audio: "Audio Output",
    out_master: "Master Audio (Full Clear Audio)",
    out_transcript: "Full Transcript (word-level timestamps)",
    out_auto_clips: "Auto Clips (Viral Highlights)",
    out_trim: "Manual Trim (Master & Auto Clips)",
    out_video: "On-Demand Video Generation",
    btn_start: "GENERATE CLEAR AUDIO",
    btn_start_video: "GENERATE VIRAL CLIPS",
    btn_starting: "Starting...",
    err_start: "Failed to start",
    err_options: "Failed to load options",
    api_title: "API & Backend",
    api_note: "Use your own Groq API key — takes effect immediately, no restart.",
    stt_label: "Transcription (STT)",
    opt_whisper: "Whisper (local)",
    opt_groq_cloud: "Groq (cloud)",
    opt_ollama: "Ollama (local)",
    llm_label: "Analysis (LLM)",
    key_label: "Groq API Key",
    key_ph: "Paste your key (gsk_...)",
    key_hint: "Key is stored only on this machine (settings_runtime.json).",
    key_none: "No key yet (uses .env if present)",
    status_stt: "Active STT:",
    status_llm: "Active LLM:",
    save: "Save",
    saving: "Saving...",
    saved_ok: "Saved",
    err_save: "Failed to save settings",
    start_upload: "Start from Upload",
  },
  ar: {
    ui_lang: "لغة الواجهة",
    source_change: "تغيير",
    banner_stt_whisper: "التحويل: Whisper {m} ({d})",
    banner_stt_whisper_cpu:
      "التحويل: Whisper {m} (معالج) — أبطأ من بطاقة الرسوميات؛ اختر Groq من بطاقة الـ API للسحابة",
    banner_stt_groq: "التحويل: Groq (سحابة) — سريع ويحتاج إنترنت",
    lang_title: "لغة الصوت",
    lang_note: "لغة الكلام — تُستخدم في التحويل (Whisper محلي / Groq).",
    content_type: "نوع المحتوى",
    duration: "المدة المستهدفة",
    aspect: "نسبة الأبعاد",
    speaker: "تخطيط المتحدثين",
    sp_auto: "تلقائي (مُوصى به)",
    sp_auto_d: "يرصد الوجوه في كل مقطع ويختار التخطيط تلقائياً",
    sp_single: "أفراد (تتبع تلقائي)",
    sp_single_d: "الكاميرا تتابع الشخص المتحدث",
    sp_split: "شاشة مقسمة",
    sp_split_d: "جميع المتحدثين معاً (بودكاست/مقابلة)",
    audio_title: "وضع الصوت",
    audio_note:
      "المخرجات: صوت رئيسي نظيف + نص كامل + مقاطع تلقائية (60-180 ثانية). نسبة الأبعاد وتخطيط المتحدثين لا تنطبق على الصوت.",
    output_audio: "مخرجات الصوت",
    out_master: "الصوت الرئيسي (صافٍ بالكامل)",
    out_transcript: "النص الكامل (طوابع زمنية بالكلمة)",
    out_auto_clips: "مقاطع تلقائية (لحظات فايرال)",
    out_trim: "قص يدوي (الرئيسي والمقاطع التلقائية)",
    out_video: "توليد الفيديو عند الطلب",
    btn_start: "إنشاء الصوت الصافي",
    btn_start_video: "إنشاء المقاطع الفيرالية",
    btn_starting: "جارٍ البدء...",
    err_start: "فشل بدء المعالجة",
    err_options: "فشل تحميل الخيارات",
    api_title: "الواجهة الخلفية و API",
    api_note: "استخدم مفتاح Groq الخاص بك — يسري فوراً دون إعادة تشغيل.",
    stt_label: "التحويل (STT)",
    opt_whisper: "Whisper (محلي)",
    opt_groq_cloud: "Groq (سحابة)",
    opt_ollama: "Ollama (محلي)",
    llm_label: "التحليل (LLM)",
    key_label: "مفتاح Groq",
    key_ph: "ألصق مفتاحك (gsk_...)",
    key_hint: "يُحفظ المفتاح على هذا الجهاز فقط (settings_runtime.json).",
    key_none: "لا يوجد مفتاح بعد (يُستخدم .env إن وُجد)",
    status_stt: "STT النشط:",
    status_llm: "LLM النشط:",
    save: "حفظ",
    saving: "جارٍ الحفظ...",
    saved_ok: "تم الحفظ",
    err_save: "فشل حفظ الإعدادات",
    start_upload: "ابدأ من الرفع",
  },
};

function applyDir(lang: UILang) {
  if (typeof document === "undefined") return;
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
}

export function useUILang() {
  const [lang, setLangState] = useState<UILang>("id");

  useEffect(() => {
    const saved = (localStorage.getItem(LS_KEY) as UILang) || "id";
    setLangState(saved);
    applyDir(saved);
  }, []);

  const setLang = useCallback((l: UILang) => {
    localStorage.setItem(LS_KEY, l);
    setLangState(l);
    applyDir(l);
  }, []);

  // Interpolasi sederhana {m}/{d} untuk string template.
  const t = useCallback(
    (key: string, vars?: Record<string, string>) => {
      let s = DICT[lang][key] ?? DICT.id[key] ?? key;
      if (vars) for (const [k, v] of Object.entries(vars)) s = s.replace(`{${k}}`, v);
      return s;
    },
    [lang],
  );

  return { lang, setLang, t };
}
