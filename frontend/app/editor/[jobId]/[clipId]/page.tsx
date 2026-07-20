"use client";

// Editor per-klip.
// - Title & caption: disimpan via PATCH (tanpa render ulang).
// - Trim: memotong FILE KLIP hasil langsung (cepat, tanpa sumber) via POST /trim.
//   Preview-nya klip itu sendiri di panel kiri.
// - Layout pembicara: render ulang dari video sumber via POST /recut (berat,
//   butuh source.mp4 masih ada). Dipisah dari trim sesuai best practice.

import { useEffect, useMemo, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, Loader2, Save, Check, Scissors, Users } from "lucide-react";
import {
  getResult,
  patchClip,
  trimClip,
  recutClip,
  clipUrl,
  type Clip,
  type SourceInfo,
  type SpeakerMode,
} from "@/lib/api";
import TrimSlider from "@/components/TrimSlider";

const SPEAKER_MODES: { value: SpeakerMode; label: string; hint: string }[] = [
  { value: "auto", label: "Auto", hint: "Deteksi jumlah wajah otomatis" },
  { value: "single", label: "Kamera tunggal", hint: "Ikuti 1 pembicara aktif" },
  { value: "split", label: "Split-screen", hint: "Panel per wajah" },
];

export default function EditorPage() {
  const { jobId, clipId } = useParams<{ jobId: string; clipId: string }>();
  const router = useRouter();
  const id = Number(clipId);

  const [clip, setClip] = useState<Clip | null>(null);
  const [title, setTitle] = useState("");
  const [caption, setCaption] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Cache-buster: dinaikkan tiap trim/recut sukses agar <video> memuat versi baru.
  const [ver, setVer] = useState(0);
  const [source, setSource] = useState<SourceInfo | null>(null);

  // --- Trim (potong klip hasil langsung) ---
  // Rentang RELATIF ke klip saat ini (0..durasi klip), bukan relatif sumber.
  const clipVideoRef = useRef<HTMLVideoElement | null>(null);
  const [clipDur, setClipDur] = useState(0);
  const [tStart, setTStart] = useState(0);
  const [tEnd, setTEnd] = useState(0);
  const [trimming, setTrimming] = useState(false);

  // --- Layout (render ulang dari sumber) ---
  const [mode, setMode] = useState<SpeakerMode>("single");
  const [recutting, setRecutting] = useState(false);

  const [actionMsg, setActionMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!jobId) return;
    getResult(jobId)
      .then((d) => {
        const c = d.clips.find((x) => x.id === id);
        if (!c) {
          setError("Klip tidak ditemukan.");
          return;
        }
        setClip(c);
        setTitle(c.title);
        setCaption(c.caption);
        setMode((c.speaker_mode as SpeakerMode) ?? "single");
        setSource(d.source);
      })
      .catch((e) => setError(e.message));
  }, [jobId, id]);

  const dirty = clip !== null && (title !== clip.title || caption !== clip.caption);

  // Trim dianggap berubah kalau memangkas > 0.1s dari salah satu ujung.
  const trimDirty = clipDur > 0 && (tStart > 0.1 || tEnd < clipDur - 0.1) && tEnd > tStart;
  // Layout berubah dari klip saat ini?
  const layoutDirty = clip !== null && mode !== ((clip.speaker_mode as SpeakerMode) ?? "single");

  async function save() {
    if (!clip || !dirty) return;
    setSaving(true);
    setError(null);
    try {
      const updated = await patchClip(jobId, id, { title, caption });
      setClip(updated);
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Gagal menyimpan");
    } finally {
      setSaving(false);
    }
  }

  // Saat metadata klip termuat → set durasi & rentang trim penuh.
  function onClipMeta() {
    const v = clipVideoRef.current;
    if (!v || !isFinite(v.duration)) return;
    setClipDur(v.duration);
    setTStart(0);
    setTEnd(v.duration);
  }

  async function trim() {
    if (!clip || !trimDirty || trimming) return;
    setTrimming(true);
    setActionMsg(null);
    setError(null);
    try {
      const updated = await trimClip(jobId, id, { start: tStart, end: tEnd });
      setClip(updated);
      setVer((v) => v + 1); // muat klip terpotong
      // clipDur/tStart/tEnd akan direset oleh onClipMeta saat video baru termuat.
      setActionMsg("Klip berhasil dipotong.");
      setTimeout(() => setActionMsg(null), 2500);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Gagal memotong klip");
    } finally {
      setTrimming(false);
    }
  }

  async function recut() {
    if (!clip || !layoutDirty || recutting) return;
    setRecutting(true);
    setActionMsg(null);
    setError(null);
    try {
      const updated = await recutClip(jobId, id, { speaker_mode: mode });
      setClip(updated);
      setMode((updated.speaker_mode as SpeakerMode) ?? "single");
      setVer((v) => v + 1);
      setActionMsg("Layout berhasil diterapkan.");
      setTimeout(() => setActionMsg(null), 2500);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Gagal menerapkan layout");
    } finally {
      setRecutting(false);
    }
  }

  if (error && !clip) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-4">
        <p className="text-sm text-red-400">{error}</p>
        <button
          onClick={() => router.push(`/results/${jobId}`)}
          className="text-sm text-brand-to hover:underline"
        >
          Kembali ke hasil
        </button>
      </main>
    );
  }

  if (!clip) {
    return (
      <main className="flex min-h-screen items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-brand-to" />
      </main>
    );
  }

  const videoSrc = `${clipUrl(clip.video_url)}?v=${ver}`;
  const busy = trimming || recutting;

  return (
    <main className="mx-auto max-w-6xl px-6 py-10">
      <button
        onClick={() => router.push(`/results/${jobId}`)}
        className="mb-6 flex items-center gap-2 text-sm text-white/50 transition hover:text-white"
      >
        <ArrowLeft className="h-4 w-4" /> Kembali ke galeri
      </button>

      <div className="grid gap-8 lg:grid-cols-2">
        {/* Kiri: preview video klip (sekaligus preview trim) */}
        <div className="flex flex-col">
          <div className="relative mx-auto aspect-[9/16] w-full max-w-sm overflow-hidden rounded-2xl border border-line bg-black">
            <video
              key={ver}
              ref={clipVideoRef}
              src={videoSrc}
              controls
              preload="metadata"
              onLoadedMetadata={onClipMeta}
              className="h-full w-full object-contain"
            />
            {busy && (
              <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-black/70 backdrop-blur-sm">
                <Loader2 className="h-7 w-7 animate-spin text-brand-to" />
                <p className="text-sm text-white/70">
                  {trimming ? "Memotong klip..." : "Merender ulang klip..."}
                </p>
              </div>
            )}
          </div>
        </div>

        {/* Kanan: panel edit */}
        <div className="flex flex-col gap-6">
          <div>
            <div className="mb-2 flex items-center gap-2">
              <span className="rounded-md bg-brand-to/15 px-2 py-1 text-xs font-bold text-brand-to">
                Skor {clip.score}
              </span>
              {clip.reason && (
                <span className="text-xs text-white/40">{clip.reason}</span>
              )}
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-white/50">
              Judul
            </label>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full rounded-xl border border-line bg-ink-800 px-4 py-3 text-sm text-white outline-none transition focus:border-brand-to"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-white/50">
              Caption
            </label>
            <textarea
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              rows={5}
              className="w-full resize-y rounded-xl border border-line bg-ink-800 px-4 py-3 text-sm leading-relaxed text-white outline-none transition focus:border-brand-to"
            />
          </div>

          <button
            onClick={save}
            disabled={!dirty || saving}
            className="flex items-center justify-center gap-2 rounded-xl bg-brand-gradient py-3 text-sm font-semibold text-white shadow-glow transition hover:opacity-90 disabled:opacity-40"
          >
            {saving ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" /> Menyimpan...
              </>
            ) : saved ? (
              <>
                <Check className="h-4 w-4" /> Tersimpan
              </>
            ) : (
              <>
                <Save className="h-4 w-4" /> Simpan judul & caption
              </>
            )}
          </button>

          {(actionMsg || (error && clip)) && (
            <div>
              {actionMsg && <p className="text-xs text-emerald-400">{actionMsg}</p>}
              {error && clip && <p className="text-xs text-red-400">{error}</p>}
            </div>
          )}

          {/* Panel Trim: potong klip hasil langsung (cepat) */}
          <div className="rounded-2xl border border-line bg-ink-800/60 p-5">
            <div className="mb-4 flex items-center gap-2">
              <Scissors className="h-4 w-4 text-brand-to" />
              <h2 className="text-sm font-semibold text-white">Potong klip</h2>
            </div>

            {clipDur > 0 ? (
              <TrimSlider
                duration={clipDur}
                start={tStart}
                end={tEnd}
                onChange={(s, e) => {
                  setTStart(s);
                  setTEnd(e);
                }}
                onCommit={(_which, value) => {
                  // Seek preview klip ke handle yang barusan dilepas.
                  const v = clipVideoRef.current;
                  if (v && isFinite(value)) v.currentTime = value;
                }}
              />
            ) : (
              <p className="text-xs text-white/40">Memuat durasi klip...</p>
            )}

            <button
              onClick={trim}
              disabled={!trimDirty || busy}
              className="mt-4 flex w-full items-center justify-center gap-2 rounded-xl border border-brand-to/40 bg-brand-to/10 py-3 text-sm font-semibold text-brand-to transition hover:bg-brand-to/20 disabled:opacity-40"
            >
              {trimming ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" /> Memotong...
                </>
              ) : (
                <>
                  <Scissors className="h-4 w-4" /> Potong klip
                </>
              )}
            </button>
            <p className="mt-2 text-[11px] leading-relaxed text-white/30">
              Memotong file klip yang sudah jadi — cepat, layout tidak berubah.
            </p>
          </div>

          {/* Panel Layout: render ulang dari sumber (berat) */}
          <div className="rounded-2xl border border-line bg-ink-800/60 p-5">
            <div className="mb-4 flex items-center gap-2">
              <Users className="h-4 w-4 text-brand-to" />
              <h2 className="text-sm font-semibold text-white">Layout pembicara</h2>
            </div>

            <div className="grid grid-cols-3 gap-2">
              {SPEAKER_MODES.map((m) => (
                <button
                  key={m.value}
                  type="button"
                  disabled={!source?.available}
                  onClick={() => setMode(m.value)}
                  title={source?.available ? m.hint : "Sumber sudah dibersihkan"}
                  className={[
                    "rounded-xl border px-2 py-2.5 text-xs font-medium transition disabled:opacity-40",
                    mode === m.value
                      ? "border-brand-to bg-brand-to/10 text-brand-to"
                      : "border-line bg-ink-900 text-white/60 hover:border-white/20 hover:text-white",
                  ].join(" ")}
                >
                  {m.label}
                </button>
              ))}
            </div>

            <button
              onClick={recut}
              disabled={!layoutDirty || busy || !source?.available}
              className="mt-4 flex w-full items-center justify-center gap-2 rounded-xl border border-brand-to/40 bg-brand-to/10 py-3 text-sm font-semibold text-brand-to transition hover:bg-brand-to/20 disabled:opacity-40"
            >
              {recutting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" /> Merender ulang...
                </>
              ) : (
                <>
                  <Users className="h-4 w-4" /> Terapkan layout
                </>
              )}
            </button>
            <p className="mt-2 text-[11px] leading-relaxed text-white/30">
              {source?.available
                ? "Merender ulang dari video sumber. Butuh beberapa saat."
                : "Video sumber sudah dibersihkan — layout tidak bisa diubah lagi."}
            </p>
          </div>
        </div>
      </div>
    </main>
  );
}
