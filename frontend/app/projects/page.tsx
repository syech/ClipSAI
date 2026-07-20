"use client";

// Daftar project (job selesai). Yang belum disimpan menampilkan sisa waktu
// sebelum auto-hapus; klik untuk buka galeri hasilnya.

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, Loader2, Film, Clock, ShieldCheck } from "lucide-react";
import { listProjects, type Project } from "@/lib/api";

function timeLeft(expiresAt: number | null): string | null {
  if (!expiresAt) return null;
  const ms = expiresAt * 1000 - Date.now();
  if (ms <= 0) return "segera terhapus";
  const hrs = Math.floor(ms / 3_600_000);
  return hrs >= 1 ? `~${hrs} jam lagi` : `~${Math.max(1, Math.floor(ms / 60_000))} menit lagi`;
}

export default function ProjectsPage() {
  const router = useRouter();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listProjects()
      .then(setProjects)
      .catch((e) => setError(e.message));
  }, []);

  return (
    <main className="mx-auto max-w-3xl px-6 py-14">
      <button
        onClick={() => router.push("/")}
        className="mb-6 flex items-center gap-2 text-sm text-white/50 transition hover:text-white"
      >
        <ArrowLeft className="h-4 w-4" /> Beranda
      </button>

      <h1 className="mb-6 text-2xl font-bold text-white">Project</h1>

      {error && <p className="text-sm text-red-400">{error}</p>}

      {!projects && !error && (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-brand-to" />
        </div>
      )}

      {projects && projects.length === 0 && (
        <p className="text-sm text-white/50">
          Belum ada project. Proses video dulu dari beranda.
        </p>
      )}

      {projects && projects.length > 0 && (
        <div className="flex flex-col gap-3">
          {projects.map((p) => {
            const left = timeLeft(p.expires_at);
            return (
              <button
                key={p.id}
                onClick={() => router.push(`/results/${p.id}`)}
                className="flex items-center gap-4 rounded-2xl border border-line bg-ink-800 p-4 text-left transition hover:border-white/20"
              >
                <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-brand-to/10 text-brand-to">
                  <Film className="h-5 w-5" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-semibold text-white">{p.title}</p>
                  <p className="text-xs text-white/40">
                    {p.clip_count ?? 0} klip ·{" "}
                    {new Date(p.created_at * 1000).toLocaleString("id-ID", {
                      dateStyle: "medium",
                      timeStyle: "short",
                    })}
                  </p>
                </div>
                {p.saved ? (
                  <span className="flex shrink-0 items-center gap-1 text-xs font-medium text-emerald-300">
                    <ShieldCheck className="h-3.5 w-3.5" /> Tersimpan
                  </span>
                ) : (
                  <span className="flex shrink-0 items-center gap-1 text-xs text-amber-300/90">
                    <Clock className="h-3.5 w-3.5" /> {left}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </main>
  );
}
