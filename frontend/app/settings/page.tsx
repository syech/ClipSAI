"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Rocket, Loader2, FileVideo, Link2, Languages, Music } from "lucide-react";
import { getOptions, createJob, createAudioJob, type Options, type SpeakerMode, type Language } from "@/lib/api";
import { getPendingUpload, type PendingUpload } from "@/lib/store";
import Stepper from "@/components/Stepper";

const SPEAKER_MODES: { value: SpeakerMode; label: string; desc: string }[] = [
  { value: "auto", label: "Otomatis (disarankan)", desc: "Deteksi jumlah wajah tiap klip, pilih layout sendiri" },
  { value: "single", label: "Single (auto-follow)", desc: "Kamera mengikuti orang yang sedang bicara" },
  { value: "split", label: "Split-screen", desc: "Semua pembicara tampil bersamaan (podcast/interview)" },
];

const LANGUAGES: { value: Language; label: string; desc: string }[] = [
  { value: "id", label: "Indonesia", desc: "Bahasa Indonesia" },
  { value: "en", label: "English", desc: "Bahasa Inggris" },
  { value: "ar", label: "العربية", desc: "Bahasa Arab" },
];

export default function SettingsPage() {
  const router = useRouter();
  const [opts, setOpts] = useState<Options | null>(null);
  const [pending, setPending] = useState<PendingUpload | null>(null);
  const [contentType, setContentType] = useState("");
  const [duration, setDuration] = useState("");
  const [aspect, setAspect] = useState("");
  const [speaker, setSpeaker] = useState<SpeakerMode>("auto");
  const [lang, setLang] = useState<Language>("id");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Ambil pilihan upload + opsi dari backend saat mount.
  useEffect(() => {
    const p = getPendingUpload();
    if (!p) {
      // Tidak ada input (mis. user refresh) → balik ke Upload.
      router.replace("/");
      return;
    }
    setPending(p);
    getOptions()
      .then((o) => {
        setOpts(o);
        setContentType(o.defaults.content_type);
        setDuration(o.defaults.duration);
        setAspect(o.defaults.aspect_ratio);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Gagal memuat opsi"));
  }, [router]);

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
          language: lang,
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
          language: lang,
        });
        job_id = res.job_id;
        router.push(`/process/${job_id}`);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Gagal memulai");
      setBusy(false);
    }
  }

  if (!opts || !pending) {
    return (
      <main className="flex min-h-screen items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-brand-to" />
      </main>
    );
  }

  const isAudio = pending.mode === "audio";

  return (
    <main className="mx-auto max-w-4xl px-6 py-14">
      <Stepper active={1} />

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
          Ganti
        </button>
      </div>

      <div className="grid gap-8 md:grid-cols-2">
        {/* Kiri: Bahasa + Content Type + Durasi */}
        <div className="space-y-8">
          <section>
            <h2 className="mb-3 flex items-center gap-1.5 text-sm font-semibold text-white/80">
              <Languages className="h-4 w-4 text-brand-to" /> Bahasa {isAudio ? "Audio" : "Video"}
            </h2>
            <div className="grid grid-cols-3 gap-3">
              {LANGUAGES.map((l) => (
                <button
                  key={l.value}
                  onClick={() => setLang(l.value)}
                  title={l.desc}
                  className={[
                    "rounded-xl border px-4 py-3 text-center text-sm transition",
                    lang === l.value
                      ? "border-brand-to bg-brand-to/10 text-white shadow-glow"
                      : "border-line bg-ink-800 text-white/60 hover:border-white/20",
                  ].join(" ")}
                >
                  {l.label}
                </button>
              ))}
            </div>
            <p className="mt-2 text-[11px] text-white/30">
              Bahasa lisan — dipakai untuk transkripsi (Whisper lokal / Groq).
            </p>
          </section>

          <section>
            <h2 className="mb-3 text-sm font-semibold text-white/80">Content Type</h2>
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
            <h2 className="mb-3 text-sm font-semibold text-white/80">Target Duration</h2>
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
              <h2 className="mb-3 text-sm font-semibold text-white/80">Aspect Ratio</h2>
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
              <h2 className="mb-3 text-sm font-semibold text-white/80">Layout Pembicara</h2>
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
                      <span className="block text-sm font-medium">{m.label}</span>
                      <span className="block text-xs text-white/40">{m.desc}</span>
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
                <h2 className="mb-1 text-sm font-semibold text-white/80">Mode Audio</h2>
                <p className="text-xs text-white/50">
                  Output: Master Audio bersih + Transkrip penuh + Klip otomatis (30-60 detik)<br />
                  Aspect ratio &amp; layout pembicara tidak berlaku untuk audio.
                </p>
              </div>
            </section>
            
            <section>
              <h2 className="mb-3 text-sm font-semibold text-white/80">Output Audio</h2>
              <div className="space-y-2 text-sm text-white/70">
                <div className="flex items-center gap-2 rounded-lg border border-line bg-ink-800 px-3 py-2">
                  <Music className="h-4 w-4 text-brand-to" />
                  <span>Master Audio (Full Clear Audio)</span>
                </div>
                <div className="flex items-center gap-2 rounded-lg border border-line bg-ink-800 px-3 py-2">
                  <Music className="h-4 w-4 text-brand-to" />
                  <span>Transkrip Lengkap (word-level timestamps)</span>
                </div>
                <div className="flex items-center gap-2 rounded-lg border border-line bg-ink-800 px-3 py-2">
                  <Music className="h-4 w-4 text-brand-to" />
                  <span>Auto Clips (Viral Highlights 30-60s)</span>
                </div>
                <div className="flex items-center gap-2 rounded-lg border border-line bg-ink-800 px-3 py-2">
                  <Music className="h-4 w-4 text-brand-to" />
                  <span>Manual Trim (Master &amp; Auto Clips)</span>
                </div>
                <div className="flex items-center gap-2 rounded-lg border border-line bg-ink-800 px-3 py-2">
                  <Music className="h-4 w-4 text-brand-to" />
                  <span>On-Demand Video Generation</span>
                </div>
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
            <Loader2 className="h-5 w-5 animate-spin" /> Memulai...
          </>
        ) : (
          <>
            <Rocket className="h-5 w-5" /> {isAudio ? "GENERATE CLEAR AUDIO" : "GENERATE VIRAL CLIPS"}
          </>
        )}
      </button>
    </main>
  );
}