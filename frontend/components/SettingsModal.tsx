"use client";

import { useEffect, useState } from "react";
import { X, RotateCcw, Save, Loader2, Languages, KeyRound, Music, FileVideo } from "lucide-react";
import {
  getConfig, saveConfigSection, resetConfig,
  type AppConfig, type ConfigSection,
} from "@/lib/api";
import { useUILang, type UILang } from "@/lib/i18n";

const TAB_FIELDS: Record<ConfigSection, { key: string; label: string; type: "text" | "number" | "select" | "textarea" | "toggle"; options?: string[]; step?: number; min?: number; max?: number }[]> = {
  ui: [],
  api: [
    { key: "stt_backend", label: "stt_label", type: "select", options: ["whisper", "groq"] },
    { key: "llm_backend", label: "llm_label", type: "select", options: ["groq", "ollama"] },
    { key: "groq_api_key", label: "key_label", type: "text" },
  ],
  audio_processing: [
    { key: "cleaning_chain", label: "a_cleaning", type: "text" },
    { key: "enable_filler_removal", label: "a_filler_toggle", type: "toggle" },
    { key: "vad_min_speech_duration", label: "a_vad_speech", type: "number", step: 0.01, min: 0.01, max: 5 },
    { key: "vad_min_silence_duration", label: "a_vad_silence", type: "number", step: 0.01, min: 0.01, max: 5 },
    { key: "vad_threshold_db", label: "a_vad_threshold", type: "number", step: 1, min: -60, max: -20 },
    { key: "vad_merge_gap", label: "a_vad_merge", type: "number", step: 0.05, min: 0.05, max: 2 },
    { key: "silence_remove_min_duration", label: "a_silence_min", type: "number", step: 0.1, min: 0.1, max: 3 },
    { key: "whisper_word_logprob_min", label: "a_logprob", type: "number", step: 0.01, min: -2, max: 0 },
    { key: "filler_words", label: "a_filler_words", type: "textarea" },
    { key: "speech_edge_pad", label: "a_edge_pad", type: "number", step: 0.05, min: 0, max: 1 },
    { key: "output_format", label: "a_format", type: "select", options: ["mp3", "wav"] },
    { key: "output_bitrate", label: "a_bitrate", type: "select", options: ["64k", "128k", "192k", "256k", "320k"] },
    { key: "auto_clip_min_duration", label: "a_clip_min", type: "number", step: 1, min: 10, max: 300 },
    { key: "auto_clip_max_duration", label: "a_clip_max", type: "number", step: 1, min: 10, max: 600 },
  ],
  video: [
    { key: "yolo_conf", label: "v_yolo", type: "number", step: 0.05, min: 0.05, max: 0.9 },
    { key: "video_preset", label: "v_preset", type: "select", options: ["p1", "p2", "p3", "p4", "p5", "p6", "p7"] },
    { key: "video_crf", label: "v_crf", type: "number", step: 1, min: 18, max: 28 },
    { key: "speaker_layout_default", label: "v_layout", type: "select", options: ["auto", "single", "split"] },
  ],
  clips: [
    { key: "min_viral_score", label: "c_score", type: "number", step: 1, min: 0, max: 100 },
    { key: "max_auto_clips", label: "c_max", type: "number", step: 1, min: 1, max: 50 },
  ],
};

function LangSwitcher({ lang, setLang, t }: { lang: UILang; setLang: (l: UILang) => void; t: (k: string) => string }) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-[11px] text-white/30">{t("ui_lang")}</span>
      {(["id", "en", "ar"] as const).map((l) => (
        <button
          key={l}
          onClick={() => setLang(l)}
          className={[
            "rounded-md px-2 py-0.5 text-[11px] font-medium transition",
            lang === l ? "bg-brand-to/20 text-white" : "text-white/40 hover:text-white/70",
          ].join(" ")}
        >
          {l.toUpperCase()}
        </button>
      ))}
    </div>
  );
}

function Field({
  keyPath,
  value,
  type,
  options,
  step,
  min,
  max,
  onChange,
  t,
}: {
  keyPath: string;
  value: string | number | boolean | string[];
  type: "text" | "number" | "select" | "textarea" | "toggle";
  options?: string[];
  step?: number;
  min?: number;
  max?: number;
  onChange: (k: string, v: string | number | boolean | string[]) => void;
  t: (k: string) => string;
}) {
  const k = t(keyPath);

  if (type === "toggle") {
    const checked = value as boolean;
    return (
      <label className="flex items-center gap-3 rounded-lg border border-line bg-ink-800 px-3 py-2 cursor-pointer hover:border-white/20">
        <input
          type="checkbox"
          checked={checked}
          onChange={(e) => onChange(keyPath, e.target.checked)}
          className="h-4 w-4 rounded border-line bg-ink-900 text-brand-to focus:ring-brand-to"
        />
        <span className="text-sm text-white/80">{k}</span>
      </label>
    );
  }

  if (type === "select") {
    return (
      <div className="space-y-1.5">
        <label className="text-xs text-white/50">{k}</label>
        <select
          value={String(value)}
          onChange={(e) => onChange(keyPath, e.target.value)}
          className="w-full rounded-lg border border-line bg-ink-900 px-3 py-2 text-sm text-white/80 focus:border-brand-to focus:outline-none"
        >
          {options!.map((opt) => (
            <option key={opt} value={opt}>{opt}</option>
          ))}
        </select>
      </div>
    );
  }

  if (type === "textarea") {
    const arr = Array.isArray(value) ? value.join("\n") : String(value);
    return (
      <div className="space-y-1.5">
        <label className="text-xs text-white/50">{k}</label>
        <textarea
          value={arr}
          onChange={(e) => onChange(keyPath, e.target.value.split("\n").map((s) => s.trim()).filter(Boolean))}
          rows={4}
          className="w-full rounded-lg border border-line bg-ink-900 px-3 py-2 text-sm text-white/80 focus:border-brand-to focus:outline-none resize-y"
          placeholder={k}
        />
      </div>
    );
  }

  if (type === "number") {
    const num = Number(value);
    return (
      <div className="space-y-1.5">
        <label className="text-xs text-white/50">{k}</label>
        <input
          type="number"
          value={num}
          onChange={(e) => onChange(keyPath, parseFloat(e.target.value))}
          step={step}
          min={min}
          max={max}
          className="w-full rounded-lg border border-line bg-ink-900 px-3 py-2 text-sm text-white/80 focus:border-brand-to focus:outline-none"
        />
      </div>
    );
  }

  return (
    <div className="space-y-1.5">
      <label className="text-xs text-white/50">{k}</label>
      <input
        type={keyPath.endsWith("groq_api_key") ? "password" : "text"}
        value={String(value)}
        onChange={(e) => onChange(keyPath, e.target.value)}
        className="w-full rounded-lg border border-line bg-ink-900 px-3 py-2 text-sm text-white/80 focus:border-brand-to focus:outline-none"
        placeholder={k}
      />
    </div>
  );
}

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
}

export default function SettingsModal({ open, onClose }: SettingsModalProps) {
  const { lang, setLang, t } = useUILang();
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [activeTab, setActiveTab] = useState<ConfigSection>("ui");
  const [saving, setSaving] = useState<string | null>(null);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, string | number | boolean | string[]>>({});

  useEffect(() => {
    if (open) {
      getConfig().then((c) => setConfig(c)).catch(() => {});
    }
  }, [open]);

  useEffect(() => {
    if (!config || activeTab === "ui") return;
    const fields = TAB_FIELDS[activeTab];
    const initial: Record<string, string | number | boolean | string[]> = {};
    fields.forEach((f) => {
      const val = config[f.key] as string | number | boolean | string[] | undefined;
      initial[f.key] = val ?? (f.type === "toggle" ? false : f.type === "textarea" ? [] : "");
    });
    setDraft(initial);
  }, [config, activeTab]);

  function handleChange(key: string, value: string | number | boolean | string[]) {
    setDraft((d) => ({ ...d, [key]: value }));
  }

  async function handleSave() {
    if (activeTab === "ui") return;
    setSaving(activeTab);
    setSaveMsg(null);
    setSaveErr(null);
    try {
      const res = await saveConfigSection(activeTab, draft);
      setConfig(res.config);
      setSaveMsg(t("saved_ok"));
      setTimeout(() => setSaveMsg(null), 2000);
    } catch (e) {
      setSaveErr(e instanceof Error ? e.message : t("err_save_config"));
    }
    setSaving(null);
  }

  async function handleReset() {
    if (activeTab === "ui") return;
    setSaveErr(null);
    setSaveMsg(null);
    try {
      await resetConfig(activeTab);
      const c = await getConfig();
      setConfig(c);
      const fields = TAB_FIELDS[activeTab];
      const initial: Record<string, string | number | boolean | string[]> = {};
      fields.forEach((f) => {
        const val = c[f.key] as string | number | boolean | string[] | undefined;
        initial[f.key] = val ?? (f.type === "toggle" ? false : f.type === "textarea" ? [] : "");
      });
      setDraft(initial);
      setSaveMsg(t("reset_ok"));
      setTimeout(() => setSaveMsg(null), 2000);
    } catch (e) {
      setSaveErr(e instanceof Error ? e.message : t("err_save_config"));
    }
  }

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm" onClick={onClose}>
      <div className="w-full max-w-3xl max-h-[85vh] overflow-hidden rounded-xl border border-line bg-ink-800/95 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        {/* Header */}
        <div className="flex items-center justify-between border-b border-line px-5 py-3">
          <h2 className="flex items-center gap-2 text-base font-semibold text-white">
            <KeyRound className="h-5 w-5 text-brand-to" /> {t("api_title")}
          </h2>
          <button onClick={onClose} className="rounded-lg p-1 text-white/50 hover:text-white hover:bg-white/10 transition">
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Tabs */}
        <div className="border-b border-line px-4">
          <nav className="flex -mb-px overflow-x-auto" role="tablist">
            {([
              { id: "ui", label: "tab_ui", icon: <Languages className="h-4 w-4" /> },
              { id: "api", label: "tab_api", icon: <KeyRound className="h-4 w-4" /> },
              { id: "audio_processing", label: "tab_audio", icon: <Music className="h-4 w-4" /> },
              { id: "video", label: "tab_video", icon: <FileVideo className="h-4 w-4" /> },
              { id: "clips", label: "tab_clips", icon: <KeyRound className="h-4 w-4" /> },
            ] as const).map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id as ConfigSection)}
                role="tab"
                aria-selected={activeTab === tab.id}
                className={[
                  "flex items-center gap-1.5 whitespace-nowrap px-4 py-2 text-sm font-medium border-b-2 -mb-px transition",
                  activeTab === tab.id
                    ? "border-brand-to text-white"
                    : "border-transparent text-white/40 hover:text-white/70",
                ].join(" ")}
              >
                {tab.icon ?? <span className="h-4 w-4 shrink-0" />}
                {t(tab.label)}
              </button>
            ))}
          </nav>
        </div>

        {/* Content */}
        <div className="max-h-[60vh] overflow-y-auto p-5 space-y-6">
          {activeTab === "ui" && (
            <div className="space-y-6">
              <section>
                <h3 className="mb-3 flex items-center gap-1.5 text-sm font-semibold text-white/80">
                  <Languages className="h-4 w-4 text-brand-to" /> {t("ui_lang")}
                </h3>
                <p className="mb-4 text-sm text-white/40">{t("ui_lang_note")}</p>
                <LangSwitcher lang={lang} setLang={setLang} t={t} />
              </section>
              <section className="border-t border-line pt-6">
                <h3 className="mb-3 flex items-center gap-1.5 text-sm font-semibold text-white/80">
                  <KeyRound className="h-4 w-4 text-brand-to" /> {t("tab_api")}
                </h3>
                <p className="text-sm text-white/40 mb-4">{t("api_note")}</p>
              </section>
            </div>
          )}

          {activeTab !== "ui" && (
            <>
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-white/80">{t(`tab_${activeTab}`)}</h3>
                <div className="flex items-center gap-2">
                  {saveMsg && <span className="text-xs text-green-400">{saveMsg}</span>}
                  {saveErr && <span className="text-xs text-red-400">{saveErr}</span>}
                  <button
                    onClick={handleReset}
                    disabled={saving === activeTab}
                    className="flex items-center gap-1.5 rounded-lg border border-line bg-ink-900 px-3 py-1.5 text-xs text-white/70 hover:border-white/20 disabled:opacity-50"
                  >
                    <RotateCcw className="h-3 w-3" /> {t("reset")}
                  </button>
                  <button
                    onClick={handleSave}
                    disabled={saving === activeTab}
                    className="flex items-center gap-1.5 rounded-lg bg-brand-gradient px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    {saving === activeTab ? (
                      <>
                        <Loader2 className="h-3 w-3 animate-spin" /> {t("saving")}
                      </>
                    ) : (
                      <>
                        <Save className="h-3 w-3" /> {t("save")}
                      </>
                    )}
                  </button>
                </div>
              </div>

              <div className="grid gap-4 md:grid-cols-2">
                {TAB_FIELDS[activeTab].map((f) => (
                  <Field
                    key={f.key}
                    keyPath={f.key}
                    value={draft[f.key] ?? ""}
                    type={f.type}
                    options={f.options}
                    step={f.step}
                    min={f.min}
                    max={f.max}
                    onChange={handleChange}
                    t={t}
                  />
                ))}
              </div>
            </>
          )}
        </div>

        {/* Footer hint */}
        <div className="border-t border-line px-5 py-3 text-center text-xs text-white/30">
          {t("settings_note")}
        </div>
      </div>
    </div>
  );
}