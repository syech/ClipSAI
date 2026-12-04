"use client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Loader2, Sparkles, RotateCcw, Music, FileText, Scissors, Download, Play } from "lucide-react";
import Stepper from "@/components/Stepper";
import WaveformTrim from "@/components/WaveformTrim";
import ProjectBar from "@/components/ProjectBar";
import { getAudioJobResult, trimAudio, generateVideoFromAudio, type AudioJobResult, type AudioClip, type Project } from "@/lib/api";

export default function AudioResultsPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const router = useRouter();
  const [result, setResult] = useState<AudioJobResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [trimming, setTrimming] = useState<string | null>(null);
  const [generatingVideo, setGeneratingVideo] = useState<number | null>(null);
  const [showMasterTranscript, setShowMasterTranscript] = useState(false);

  useEffect(() => {
    if (!jobId) return;
    getAudioJobResult(jobId)
      .then((d) => setResult(d))
      .catch((e) => setError(e.message));
  }, [jobId]);

  const handleTrim = async (source: string, start: number, end: number) => {
    setTrimming(source);
    try {
      const res = await trimAudio(jobId!, { start, end, source, label: `trim_${Date.now()}` });
      // Refresh result to show new trim
      const fresh = await getAudioJobResult(jobId!);
      setResult(fresh);
      alert(`Trim berhasil disimpan!\nFile: ${res.path}\nTranskrip: ${res.transcript_file}`);
    } catch (e) {
      alert(`Gagal trim: ${e instanceof Error ? e.message : "Unknown error"}`);
    } finally {
      setTrimming(null);
    }
  };

  const handleGenerateVideo = async (clipId: number) => {
    setGeneratingVideo(clipId);
    try {
      const res = await generateVideoFromAudio(jobId!, { clip_id: clipId, aspect_ratio: "9:16", speaker_mode: "auto" });
      // Open video in new tab
      window.open(`/api${res.video_url}`, "_blank");
    } catch (e) {
      alert(`Gagal generate video: ${e instanceof Error ? e.message : "Unknown error"}`);
    } finally {
      setGeneratingVideo(null);
    }
  };

  const formatTime = (sec: number | null) => {
    if (!sec) return "—";
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${s.toString().padStart(2, "0")}`;
  };

  if (!result && !error) {
    return (
      <main className="mx-auto max-w-5xl px-6 py-14">
        <Stepper active={3} />
        <div className="flex justify-center py-16">
          <Loader2 className="h-8 w-8 animate-spin text-brand-to" />
        </div>
      </main>
    );
  }

  if (error) {
    return (
      <main className="mx-auto max-w-5xl px-6 py-14">
        <Stepper active={3} />
        <div className="text-center py-16">
          <p className="text-red-400">{error}</p>
          <button
            onClick={() => router.push("/")}
            className="mt-4 rounded-xl bg-brand-gradient px-6 py-2 text-white"
          >
            Kembali ke Upload
          </button>
        </div>
      </main>
    );
  }

  if (!result) return null;

  const { master_audio, full_transcript, word_timestamps_file, auto_clips, project, message } = result;

  return (
    <main className="mx-auto max-w-5xl px-6 py-14">
      <Stepper active={3} />

      <div className="mb-8 flex flex-col items-center text-center">
        <span className="flex h-12 w-12 items-center justify-center rounded-full bg-brand-to/15">
          <Sparkles className="h-6 w-6 text-brand-to" />
        </span>
        <h1 className="mt-4 text-2xl font-bold text-white">Audio Processing Selesai!</h1>
        {message && <p className="mt-2 text-sm text-white/50">{message}</p>}
        <button
          onClick={() => router.push("/")}
          className="mt-5 flex items-center gap-2 rounded-xl border border-line bg-ink-800 px-4 py-2 text-sm text-white/70 transition hover:border-white/20 hover:text-white"
        >
          <RotateCcw className="h-4 w-4" /> Proses audio lain
        </button>
      </div>

      {project && (
        <ProjectBar
          jobId={jobId!}
          project={project}
          onChange={setResult as any}
        />
      )}

      {/* Master Audio Section */}
      <section className="mb-8">
        <h2 className="mb-4 flex items-center gap-2 text-lg font-semibold text-white">
          <Music className="h-5 w-5 text-brand-to" />
          Master Audio (Full Clear Audio) — {formatTime(master_audio.duration)}
        </h2>
        
        <div className="space-y-4">
          <WaveformTrim
            audioUrl={master_audio.url ? `/api${master_audio.url}` : `/api/jobs/audio/${jobId}/master`}
            transcript={full_transcript}
            wordTimestampsUrl={`/api/jobs/audio/${jobId}/word-timestamps`}
            onTrim={(start, end) => handleTrim("master", start, end)}
            label="Master Audio"
            readOnly={!master_audio.available}
          />

          {!master_audio.available && (
            <p className="text-sm text-amber-400">
              ⚠ Master audio tidak tersedia (file mungkin sudah dibersihkan).
            </p>
          )}

          <div className="flex flex-wrap gap-3">
            {master_audio.available && master_audio.url && (
              <a
                href={`/api${master_audio.url}`}
                download="master_audio.mp3"
                className="flex items-center gap-2 rounded-lg border border-line bg-ink-700 px-4 py-2 text-sm text-white/80 transition hover:bg-ink-600"
              >
                <Download className="h-4 w-4" /> Download Master MP3
              </a>
            )}
            <button
              onClick={() => setShowMasterTranscript(!showMasterTranscript)}
              className="flex items-center gap-2 rounded-lg border border-line bg-ink-700 px-4 py-2 text-sm text-white/80 transition hover:bg-ink-600"
            >
              <FileText className="h-4 w-4" />
              {showMasterTranscript ? "Sembunyikan" : "Tampilkan"} Transkrip Penuh
            </button>
          </div>

          {showMasterTranscript && (
            <details className="mt-4">
              <summary className="cursor-pointer text-sm font-medium text-white/70 hover:text-white">
                Transkrip Lengkap ({full_transcript.length} karakter)
              </summary>
              <div className="mt-3 max-h-96 overflow-y-auto rounded-lg border border-line bg-ink-800 p-3 text-sm text-white/70 whitespace-pre-wrap font-mono text-[12px] leading-relaxed">
                {full_transcript}
              </div>
            </details>
          )}
        </div>
      </section>

      {/* Auto Clips Section */}
      <section>
        <h2 className="mb-4 flex items-center gap-2 text-lg font-semibold text-white">
          <Music className="h-5 w-5 text-brand-to" />
          Auto Clips — {auto_clips.length} Klip Viral
        </h2>

        {auto_clips.length === 0 && (
          <p className="text-center text-sm text-white/50 py-8">
            Tidak ada klip otomatis yang ditemukan.
          </p>
        )}

        <div className="space-y-6">
          {auto_clips.map((clip) => (
            <div
              key={clip.id}
              className="rounded-xl border border-line bg-ink-800 overflow-hidden"
            >
              <div className="border-b border-line bg-ink-850/50 px-4 py-3 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="rounded-full bg-brand-to/20 px-2 py-0.5 text-xs font-medium text-brand-to">
                    #{clip.id + 1}
                  </span>
                  <h3 className="font-medium text-white">{clip.title}</h3>
                  <span className="text-xs text-white/50">
                    {formatTime(clip.start_time)} – {formatTime(clip.end_time)} ({formatTime(clip.duration)})
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  {clip.available && (
                    <button
                      onClick={() => handleGenerateVideo(clip.id)}
                      disabled={generatingVideo === clip.id}
                      className="flex items-center gap-1.5 rounded-lg bg-brand-gradient px-3 py-1.5 text-xs font-medium text-white shadow-glow transition hover:opacity-90 disabled:opacity-50"
                    >
                      {generatingVideo === clip.id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <>
                          <Play className="h-3.5 w-3.5" />
                          Generate Video
                        </>
                      )}
                    </button>
                  )}
                  {clip.available && clip.audio_url && (
                    <a
                      href={`/api${clip.audio_url}`}
                      download={clip.title + ".mp3"}
                      className="flex items-center gap-1.5 rounded-lg border border-line bg-ink-700 px-3 py-1.5 text-xs text-white/80 transition hover:bg-ink-600"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Download
                    </a>
                  )}
                </div>
              </div>

              <div className="p-4">
                <WaveformTrim
                  audioUrl={clip.audio_url ? `/api${clip.audio_url}` : `/api/jobs/audio/${jobId}/clips/${clip.id}/audio`}
                  transcript={clip.transcript}
                  onTrim={(start, end) => handleTrim(`clip_${clip.id}`, start, end)}
                  label={`Auto Clip #${clip.id + 1}`}
                  readOnly={!clip.available}
                />

                {!clip.available && (
                  <p className="text-sm text-amber-400 mt-2">
                    ⚠ Audio klip ini tidak tersedia.
                  </p>
                )}

                {clip.key_quote && (
                  <p className="mt-3 rounded-lg border-l-2 border-brand-to bg-ink-700/50 px-3 py-2 text-xs text-white/80">
                    &ldquo;{clip.key_quote}&rdquo;
                  </p>
                )}
                {clip.reason && (
                  <p className="mt-3 text-xs text-white/50">
                    <strong>Alasan AI:</strong> {clip.reason}
                  </p>
                )}
                {clip.caption && (
                  <p className="mt-2 text-xs text-white/60 italic">
                    "{clip.caption}"
                  </p>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Manual Trims Info */}
      <section className="mt-8">
        <h2 className="mb-3 text-lg font-semibold text-white">Manual Trims</h2>
        <p className="text-sm text-white/50">
          Gunakan waveform di atas untuk memilih area dan klik "Simpan Trim". 
          Hasil trim akan tersimpan di folder <code className="bg-ink-700 px-1.5 py-0.5 rounded text-white/80">manual_trims/</code> 
          di direktori job server.
        </p>
      </section>
    </main>
  );
}