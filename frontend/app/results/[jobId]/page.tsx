"use client";

// Halaman Hasil (Tahap 3): galeri klip + judul project (rename) + save/expiry.
// Project yang belum disimpan terhapus otomatis ~24 jam.

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Loader2, Sparkles, RotateCcw } from "lucide-react";
import Stepper from "@/components/Stepper";
import ClipCard from "@/components/ClipCard";
import ProjectBar from "@/components/ProjectBar";
import { getResult, clipUrl, type Clip, type Project } from "@/lib/api";

export default function ResultsPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const router = useRouter();
  const [clips, setClips] = useState<Clip[] | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [msg, setMsg] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!jobId) return;
    getResult(jobId)
      .then((d) => {
        setClips(d.clips);
        setProject(d.project);
        setMsg(d.message);
      })
      .catch((e) => setError(e.message));
  }, [jobId]);

  return (
    <main className="mx-auto max-w-5xl px-6 py-14">
      <Stepper active={3} />

      <div className="mb-8 flex flex-col items-center text-center">
        <span className="flex h-12 w-12 items-center justify-center rounded-full bg-brand-to/15">
          <Sparkles className="h-6 w-6 text-brand-to" />
        </span>
        <h1 className="mt-4 text-2xl font-bold text-white">Klip Viral Siap!</h1>
        {msg && <p className="mt-2 text-sm text-white/50">{msg}</p>}
        {clips && (
          <button
            onClick={() => router.push("/")}
            className="mt-5 flex items-center gap-2 rounded-xl border border-line bg-ink-800 px-4 py-2 text-sm text-white/70 transition hover:border-white/20 hover:text-white"
          >
            <RotateCcw className="h-4 w-4" /> Proses video lain
          </button>
        )}
      </div>

      {project && (
        <ProjectBar
          jobId={jobId}
          project={project}
          onChange={setProject}
        />
      )}

      {error && <p className="text-center text-sm text-red-400">{error}</p>}

      {!clips && !error && (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-brand-to" />
        </div>
      )}

      {clips && clips.length === 0 && (
        <p className="text-center text-sm text-white/50">
          Tidak ada klip yang memenuhi ambang skor. Coba turunkan target durasi atau ganti content type.
        </p>
      )}

      {clips && clips.length > 0 && (
        <div className="mt-6 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {clips.map((c) => (
            <ClipCard key={c.id} clip={c} src={clipUrl(c.video_url)} jobId={jobId} />
          ))}
        </div>
      )}
    </main>
  );
}
