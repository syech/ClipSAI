"use client";

// Halaman Process (Tahap 2): circular progress + debug log real-time via SSE.
// Mendengarkan /api/jobs/{id}/stream; saat event "done" → pindah ke Hasil.

import { useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { AlertTriangle, ChevronRight } from "lucide-react";
import CircularProgress from "@/components/CircularProgress";
import StageBars, { AUDIO_STAGES, STAGES } from "@/components/StageBars";
import Stepper from "@/components/Stepper";
import { streamUrl } from "@/lib/api";

type LogLine = { text: string; ts: string };

// Warna baris log berdasarkan tingkat (error/warning/sukses/informasi).
function lineClass(t: string): string {
  if (t.startsWith("❌") || /gagal|error/i.test(t)) return "text-red-300";
  if (t.startsWith("⚠")) return "text-amber-300";
  if (t.startsWith("✅")) return "text-emerald-300";
  return "text-white/70";
}

// Ringkas detik jadi "X mnt Y dtk" — untuk tampilan sisa waktu.
function fmtEta(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return m > 0 ? `${m} mnt ${s} dtk` : `${s} dtk`;
}

export default function ProcessPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const router = useRouter();
  const [percent, setPercent] = useState(0);
  const [desc, setDesc] = useState("Menyiapkan...");
  const [etaSec, setEtaSec] = useState<number | null>(null);
  const [logs, setLogs] = useState<LogLine[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [logOpen, setLogOpen] = useState(true);
  const [isAudioJob, setIsAudioJob] = useState(false);
  const logEndRef = useRef<HTMLDivElement>(null);
  // Ref supaya redirect tetap tahu jenis job walau SSE "done" datang duluan.
  const isAudioRef = useRef(false);
  // Janji resolusi jenis job — dipakai ulang saat event "done" supaya
  // redirect tidak salah walau fetch status belum selesai.
  const jobTypeRef = useRef<Promise<boolean> | null>(null);

  // Check job type (audio vs video) untuk menentukan halaman tujuan.
  useEffect(() => {
    if (!jobId) return;
    const p = fetch(`/api/jobs/${jobId}`, { cache: "no-store" })
      .then((r) => r.json())
      .then((data) => {
        const isAudio = Boolean(data.is_audio);
        isAudioRef.current = isAudio;
        setIsAudioJob(isAudio);
        return isAudio;
      })
      .catch(() => false);
    jobTypeRef.current = p;
  }, [jobId]);

  useEffect(() => {
    if (!jobId) return;
    const es = new EventSource(streamUrl(jobId));

    es.onmessage = async (e) => {
      let ev: any;
      try {
        ev = JSON.parse(e.data);
      } catch {
        return;
      }
      if (ev.type === "progress") {
        if (typeof ev.percent === "number") setPercent(ev.percent);
        if (ev.desc) setDesc(ev.desc);
        if (typeof ev.eta_sec === "number") setEtaSec(ev.eta_sec);
        else setEtaSec(null);
        if (ev.log) {
          setLogs((prev) => [
            ...prev,
            { text: ev.log, ts: new Date().toLocaleTimeString("id-ID", { hour12: false }) },
          ]);
        }
      } else if (ev.type === "done") {
        es.close();
        setPercent(100);
        // Tunggu jenis job pasti agar tidak salah halaman tujuan.
        const isAudio = isAudioRef.current || (await jobTypeRef.current) || false;
        // Beri jeda singkat agar user lihat 100%, lalu ke Hasil.
        const targetPath = isAudio ? `/audio-results/${jobId}` : `/results/${jobId}`;
        setTimeout(() => router.push(targetPath), 700);
      } else if (ev.type === "error") {
        es.close();
        setError(ev.error || "Pipeline gagal.");
      }
    };

    es.onerror = () => {
      // EventSource auto-reconnect; hanya tandai jika benar-benar tertutup.
      if (es.readyState === EventSource.CLOSED) {
        setError((prev) => prev ?? "Koneksi ke server terputus.");
      }
    };

    return () => es.close();
  }, [jobId, router, isAudioJob]);

  // Auto-scroll log ke bawah.
  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs]);

  return (
    <main className="mx-auto flex min-h-screen max-w-5xl flex-col px-6 py-14">
      <Stepper active={2} />

      <div className="mt-4 space-y-6">
        {/* Panel utama: ring + status di kiri, rincian tahap di kanan */}
        <section className="rounded-2xl border border-line bg-ink-800 p-8">
          <div className="flex flex-col items-center gap-10 lg:flex-row lg:items-center lg:gap-12">
            <div className="flex shrink-0 flex-col items-center">
              <CircularProgress percent={percent} />
              <p className="mt-5 max-w-[260px] text-center text-sm text-white/70">{desc}</p>
              {etaSec !== null && percent < 100 && (
                <p className="mt-1.5 max-w-[260px] text-center text-xs tabular-nums text-white/40">
                  sisa ±{fmtEta(etaSec)} · selesai ±
                  {new Date(Date.now() + etaSec * 1000).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" })}
                </p>
              )}
            </div>
            <div className="w-full flex-1">
              <StageBars percent={percent} stages={isAudioJob ? AUDIO_STAGES : STAGES} />
            </div>
          </div>
        </section>

        {error && (
          <div className="flex items-center gap-2 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
            <button
              onClick={() => router.push("/")}
              className="ml-auto shrink-0 text-xs text-red-200 underline hover:text-white"
            >
              Mulai ulang
            </button>
          </div>
        )}

        {/* Debug log ala terminal — collapsible */}
        <section className="rounded-2xl border border-line bg-ink-800 p-5">
          <button
            onClick={() => setLogOpen((v) => !v)}
            className="flex w-full items-center gap-2 text-xs font-semibold uppercase tracking-wide text-white/40 transition hover:text-white/70"
          >
            <ChevronRight
              className={[
                "h-3.5 w-3.5 transition-transform",
                logOpen ? "rotate-90" : "",
              ].join(" ")}
            />
            Log Proses
            {!error && percent < 100 && (
              <span className="flex items-center gap-1 text-[10px] normal-case tracking-normal text-brand-to">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brand-to" />
                live
              </span>
            )}
            {logs.length > 0 && (
              <span className="ml-auto rounded-full bg-ink-700 px-2 py-0.5 text-[10px] tabular-nums text-white/40">
                {logs.length}
              </span>
            )}
          </button>
          {logOpen && (
            <div className="mt-3 h-64 overflow-y-auto rounded-xl border border-line bg-ink-900 p-4 font-mono text-xs leading-relaxed">
              {logs.length === 0 ? (
                <p className="text-white/25">Menunggu output pipeline...</p>
              ) : (
                logs.map((l, i) => (
                  <div key={i} className="flex gap-2">
                    <span className="shrink-0 tabular-nums text-white/25">{l.ts}</span>
                    <span className={lineClass(l.text)}>{l.text}</span>
                  </div>
                ))
              )}
              <div ref={logEndRef} />
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
