"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Rocket, Loader2, FileVideo, Link2, Languages, Music, KeyRound, ArrowLeft } from "lucide-react";
import {
  getOptions, createJob, createAudioJob, getSettings, saveSettings,
  type Options, type SpeakerMode, type Language, type AppSettings,
} from "@/lib/api";
import { getPendingUpload, type PendingUpload } from "@/lib/store";
import { useUILang, type UILang } from "@/lib/i18n";
import Stepper from "@/components/Stepper";

const SPEAKER_MODES: { value: SpeakerMode; kLabel: string; kDesc: string }[] = [
  { value: "auto", kLabel: "sp_auto", kDesc: "sp_auto_d" },
  { value: "single", kLabel: "sp_single", kDesc: "sp_single_d" },
  { value: "split", kLabel: "sp_split", kDesc: "sp_split_d" },
];

const LANGUAGES: { value: Language; label: string; desc: string }[] = [
  { value: "id", label: "Indonesia", desc: "Bahasa Indonesia" },
  { value: "en", label: "English", desc: "Bahasa Inggris" },
  { value: "ar", label: "العربية", desc: "Bahasa Arab" },
];

// Ganti bahasa UI (id/en/ar) — AR memaksa direction RTL.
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

// Kartu setelan API/backend: backend STT/LLM + API key Groq. Simpan → POST
// /settings, langsung aktif di backend tanpa restart.
function ApiCard(props: {
  t: (k: string, v?: Record<string, string>) => string;
  settings: AppSettings | null;
  sttB: string; llmB: string;
  setSttB: (v: string) => void; setLlmB: (v: string) => void;
  apiKey: string; setApiKey: (v: string) => void;
  saving: boolean; saveMsg: string | null; saveErr: string | null;
  onSave: () => void;
}) {
  const { t, settings, sttB, llmB, setSttB, setLlmB, apiKey, setApiKey, saving, saveMsg, saveErr, onSave } = props;
  const optCls = (active: boolean) =>
    [
      "flex-1 rounded-lg border px-3 py-2 text-xs transition",
      active
        ? "border-brand-to bg-brand-to/10 text-white"
        : "border-line bg-ink-800 text-white/50 hover:border-white/20",
    ].join(" ");
  const sttActive = settings?.stt_status;
  return (
    <section className="rounded-xl border border-line bg-ink-800/60 p-5">
      <h2 className="mb-1 flex items-center gap-1.5 text-sm font-semibold text-white/80">
        <KeyRound className="h-4 w-4 text-brand-to" /> {t("api_title")}
      </h2>
      <p className="mb-4 text-[11px] text-white/40">{t("api_note")}</p>

      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <div className="mb-1.5 text-xs text-white/60">{t("stt_label")}</div>
          <div className="flex gap-2">
            <button onClick={() => setSttB("whisper")} className={optCls(sttB === "whisper")}>{t("opt_whisper")}</button>
            <button onClick={() => setSttB("groq")} className={optCls(sttB === "groq")}>{t("opt_groq_cloud")}</button>
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-xs text-white/60">{t("llm_label")}</div>
          <div className="flex gap-2">
            <button onClick={() => setLlmB("groq")} className={optCls(llmB === "groq")}>{t("opt_groq_cloud")}</button>
            <button onClick={() => setLlmB("ollama")} className={optCls(llmB === "ollama")}>{t("opt_ollama")}</button>
          </div>
        </div>
      </div>

      <div className="mt-4">
        <div className="mb-1.5 text-xs text-white/60">{t("key_label")}</div>
        <div className="flex gap-2">
          <input
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder={
              settings?.groq_api_key_masked
                ? `${settings.groq_api_key_masked} — ${t("key_hint")}`
                : t("key_ph")
            }
            autoComplete="off"
            className="w-full rounded-lg border border-line bg-ink-900 px-3 py-2 text-sm text-white/80 placeholder:text-white/25 focus:border-brand-to focus:outline-none"
          />
          <button
            onClick={onSave}
            disabled={saving}
            className="shrink-0 rounded-lg bg-brand-gradient px-4 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
          >
            {saving ? t("saving") : t("save")}
          </button>
        </div>
        <div className="mt-1.5 min-h-4 text-[11px]">
          {saveErr ? (
            <span className="text-red-400">{saveErr}</span>
          ) : saveMsg ? (
            <span className="text-green-400">{saveMsg}</span>
          ) : settings && !settings.has_groq_key ? (
            <span className="text-white/30">{t("key_none")}</span>
          ) : null}
        </div>
      </div>

      {settings && (
        <div className="mt-3 flex flex-col gap-1 border-t border-line pt-3 text-[11px] text-white/40">
          <span>
            {t("status_stt")}{" "}
            {sttActive?.backend === "whisper"
              ? sttActive.device === "cpu"
                ? t("banner_stt_whisper_cpu", { m: sttActive.model ?? "" })
                : t("banner_stt_whisper", { m: sttActive.model ?? "", d: sttActive.device ?? "GPU" })
              : t("banner_stt_groq")}
          </span>
          <span>
            {t("status_llm")} {settings.llm_status.backend === "groq" ? t("opt_groq_cloud") : t("opt_ollama")}
          </span>
        </div>
      )}
    </section>
  );
}

export default function SettingsPage() {
  const router = useRouter();
  const { lang, setLang, t } = useUILang();
  const [opts, setOpts] = useState<Options | null>(null);
  const [pending, setPending] = useState<PendingUpload | null>(null);
  const [contentType, setContentType] = useState("");
  const [duration, setDuration] = useState("");
  const [aspect, setAspect] = useState("");
  const [speaker, setSpeaker] = useState<SpeakerMode>("auto");
  const [langSpoken, setLangSpoken] = useState<Language>("id");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // State kartu API
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [sttB, setSttB] = useState("whisper");
  const [llmB, setLlmB] = useState("ollama");
  const [apiKey, setApiKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);

  // Muat opsi + setelan API saat mount. Tanpa pending upload, halaman tetap
  // berguna (kartu API) — dulu di-redirect paksa ke /.
  useEffect(() => {
    setPending(getPendingUpload());
    getOptions()
      .then((o) => {
        setOpts(o);
        setContentType(o.defaults.content_type);
        setDuration(o.defaults.duration);
        setAspect(o.defaults.aspect_ratio);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Gagal memuat opsi"));
    getSettings()
      .then((s) => {
        setSettings(s);
        setSttB(s.stt_backend);
        setLlmB(s.llm_backend);
      })
      .catch(() => {});
  }, []);

  async function saveApi() {
    setSaving(true);
    setSaveMsg(null);
    setSaveErr(null);
    try {
      const s = await saveSettings({
        stt_backend: sttB,
        llm_backend: llmB,
        ...(apiKey.trim() ? { groq_api_key: apiKey.trim() } : {}),
      });
      setSettings(s);
      setApiKey("");
      setSaveMsg(t("saved_ok"));
    } catch (e) {
      setSaveErr(e instanceof Error ? e.message : "Gagal menyimpan setelan");
    }
    setSaving(false);
  }

  async function generate() {
    if (!pending) return;
    setBusy(true);
    setError(null);
    try {
      let job_id: string;
      if (pending.mode === "audio") {
        const res = await createAudioJob({
          file: pending.file ?? undefined,
          url: pending.url || undefined,
          content_type: contentType,
          duration_mode: duration,
          language: langSpoken,
        });
        job_id = res.job_id;
        router.push(`/process/${job_id}`);
      } else {
        const res = await createJob({
          file: pending.file ?? undefined,
          url: pending.url || undefined,
          content_type: contentType,
          duration_mode: duration,
          aspect_ratio: aspect,
          speaker_mode: speaker,
          language: langSpoken,
        });
        job_id = res.job_id;
        router.push(`/process/${job_id}`);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Gagal memulai");
      setBusy(false);
    }
  }

  if (!opts) {
    return (
      <main className="flex min-h-screen items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-brand-to" />
      </main>
    );
  }

  const apiCard = (
    <ApiCard
      t={t}
      settings={settings}
      sttB={sttB} llmB={llmB}
      setSttB={setSttB} setLlmB={setLlmB}
      apiKey={apiKey} setApiKey={setApiKey}
      saving={saving} saveMsg={saveMsg} saveErr={saveErr}
      onSave={saveApi}
    />
  );

  // Tanpa upload aktif: halaman setelan murni (API + bahasa UI).
  if (!pending) {
    return (
      <main className="mx-auto max-w-2xl px-6 py-14">
        <div className="mb-8 flex items-center justify-between">
          <h1 className="text-lg font-bold text-white">ClipSAI — {t("api_title")}</h1>
          <LangSwitcher lang={lang} setLang={setLang} t={t} />
        </div>
        {apiCard}
        <button
          onClick={() => router.push("/")}
          className="mt-8 flex w-full items-center justify-center gap-2 rounded-xl border border-line bg-ink-800 py-3 text-sm text-white/70 transition hover:border-white/20 hover:text-white"
        >
          <ArrowLeft className="h-4 w-4" /> {t("start_upload")}
        </button>
      </main>
    );
  }

  const isAudio = pending.mode === "audio";

  return (
    <main className="mx-auto max-w-4xl px-6 py-14">
      <div className="mb-6 flex items-center justify-between">
        <Stepper active={1} />
        <LangSwitcher lang={lang} setLang={setLang} t={t} />
      </div>

      {/* Ringkasan sumber */}
      <div className="mb-8 flex items-center gap-3 rounded-xl border border-line bg-ink-800 px-4 py-3">
        {pending.file ? (
          isAudio ? <Music className="h-4 w-4 shrink-0 text-brand-to" /> : <FileVideo className="h-4 w-4 shrink-0 text-brand-to" />
        ) : (
          <Link2 className="h-4 w-4 shrink-0 text-brand-to" />
        )}
        <span className="truncate text-sm text-white/70">{pending.label}</span>
        <button
          onClick={() => router.push("/")}
          className="ml-auto shrink-0 text-xs text-white/40 hover:text-white/70"
        >
          {t("source_change")}
        </button>
      </div>

      {apiCard}

      <div className="mt-8 grid gap-8 md:grid-cols-2">
        {/* Kiri: Bahasa + Content Type + Durasi */}
        <div className="space-y-8">
          <section>
            <h2 className="mb-3 flex items-center gap-1.5 text-sm font-semibold text-white/80">
              <Languages className="h-4 w-4 text-brand-to" /> {isAudio ? t("lang_title_audio") : t("lang_title_video")}
            </h2>
            <div className="grid grid-cols-3 gap-3">
              {LANGUAGES.map((l) => (
                <button
                  key={l.value}
                  onClick={() => setLangSpoken(l.value)}
                  title={l.desc}
                  className={[
                    "rounded-xl border px-4 py-3 text-center text-sm transition",
                    langSpoken === l.value
                      ? "border-brand-to bg-brand-to/10 text-white shadow-glow"
                      : "border-line bg-ink-800 text-white/60 hover:border-white/20",
                  ].join(" ")}
                >
                  {l.label}
                </button>
              ))}
            </div>
            <p className="mt-2 text-[11px] text-white/30">{t("lang_note")}</p>
          </section>

          <section>
            <h2 className="mb-3 text-sm font-semibold text-white/80">{t("content_type")}</h2>
            <div className="grid grid-cols-2 gap-3">
              {opts.content_types.map((ct) => (
                <button
                  key={ct}
                  onClick={() => setContentType(ct)}
                  className={[
                    "rounded-xl border px-4 py-3 text-left text-sm transition",
                    contentType === ct
                      ? "border-brand-to bg-brand-to/10 text-white shadow-glow"
                      : "border-line bg-ink-800 text-white/60 hover:border-white/20",
                  ].join(" ")}
                >
                  {ct}
                </button>
              ))}
            </div>
          </section>

          <section>
            <h2 className="mb-3 text-sm font-semibold text-white/80">{t("duration")}</h2>
            <div className="space-y-2">
              {opts.durations.map((d) => (
                <button
                  key={d}
                  onClick={() => setDuration(d)}
                  className={[
                    "flex w-full items-center gap-3 rounded-xl border px-4 py-3 text-left text-sm transition",
                    duration === d
                      ? "border-brand-to bg-brand-to/10 text-white"
                      : "border-line bg-ink-800 text-white/60 hover:border-white/20",
                  ].join(" ")}
                >
                  <span
                    className={[
                      "flex h-4 w-4 items-center justify-center rounded-full border-2 transition",
                      duration === d ? "border-brand-to" : "border-white/25",
                    ].join(" ")}
                  >
                    {duration === d && <span className="h-2 w-2 rounded-full bg-brand-to" />}
                  </span>
                  {d}
                </button>
              ))}
            </div>
          </section>
        </div>

        {/* Kanan: Video options atau Audio info */}
        {!isAudio && (
          <div className="space-y-8">
            <section>
              <h2 className="mb-3 text-sm font-semibold text-white/80">{t("aspect")}</h2>
              <div className="grid grid-cols-2 gap-3">
                {opts.aspect_ratios.map((ar) => (
                  <button
                    key={ar}
                    onClick={() => setAspect(ar)}
                    className={[
                      "rounded-xl border px-4 py-4 text-left text-sm transition",
                      aspect === ar
                        ? "border-brand-to bg-brand-to/10 text-white shadow-glow"
                        : "border-line bg-ink-800 text-white/60 hover:border-white/20",
                    ].join(" ")}
                  >
                    {ar}
                  </button>
                ))}
              </div>
            </section>

            <section>
              <h2 className="mb-3 text-sm font-semibold text-white/80">{t("speaker")}</h2>
              <div className="space-y-2">
                {SPEAKER_MODES.map((m) => (
                  <button
                    key={m.value}
                    onClick={() => setSpeaker(m.value)}
                    className={[
                      "flex w-full items-start gap-3 rounded-xl border px-4 py-3 text-left transition",
                      speaker === m.value
                        ? "border-brand-to bg-brand-to/10 text-white"
                        : "border-line bg-ink-800 text-white/60 hover:border-white/20",
                    ].join(" ")}
                  >
                    <span
                      className={[
                        "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border-2 transition",
                        speaker === m.value ? "border-brand-to" : "border-white/25",
                      ].join(" ")}
                    >
                      {speaker === m.value && <span className="h-2 w-2 rounded-full bg-brand-to" />}
                    </span>
                    <span>
                      <span className="block text-sm font-medium">{t(m.kLabel)}</span>
                      <span className="block text-xs text-white/40">{t(m.kDesc)}</span>
                    </span>
                  </button>
                ))}
              </div>
            </section>
          </div>
        )}

        {isAudio && (
          <div className="space-y-8">
            <section>
              <div className="rounded-xl border border-brand-to/30 bg-brand-to/5 p-4 text-center">
                <Music className="mx-auto mb-2 h-8 w-8 text-brand-to" />
                <h2 className="mb-1 text-sm font-semibold text-white/80">{t("audio_title")}</h2>
                <p className="text-xs text-white/50">{t("audio_note")}</p>
              </div>
            </section>

            <section>
              <h2 className="mb-3 text-sm font-semibold text-white/80">{t("output_audio")}</h2>
              <div className="space-y-2 text-sm text-white/70">
                {[
                  "out_master",
                  "out_transcript",
                  "out_auto_clips",
                  "out_trim",
                  "out_video",
                ].map((k) => (
                  <div key={k} className="flex items-center gap-2 rounded-lg border border-line bg-ink-800 px-3 py-2">
                    <Music className="h-4 w-4 text-brand-to" />
                    <span>{t(k)}</span>
                  </div>
                ))}
              </div>
            </section>
          </div>
        )}
      </div>

      {error && <p className="mt-6 text-sm text-red-400">{error}</p>}

      {/* Generate */}
      <button
        onClick={generate}
        disabled={busy}
        className="mt-10 flex w-full items-center justify-center gap-2 rounded-xl bg-brand-gradient py-4 text-base font-bold text-white shadow-glow transition hover:opacity-90 disabled:opacity-50"
      >
        {busy ? (
          <>
            <Loader2 className="h-5 w-5 animate-spin" /> {t("btn_starting")}
          </>
        ) : (
          <>
            <Rocket className="h-5 w-5" /> {isAudio ? t("btn_start") : t("btn_start_video")}
          </>
        )}
      </button>
    </main>
  );
}
