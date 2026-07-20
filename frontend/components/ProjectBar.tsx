"use client";

// Bar project di atas galeri: rename judul, status simpan, peringatan auto-hapus.

import { useState } from "react";
import { Check, Save, Pencil, Clock, ShieldCheck, Loader2 } from "lucide-react";
import { patchProject, type Project } from "@/lib/api";

// Sisa waktu sebelum auto-hapus, dalam teks ringkas ("~23 jam", "~45 menit").
function timeLeft(expiresAt: number | null): string | null {
  if (!expiresAt) return null;
  const ms = expiresAt * 1000 - Date.now();
  if (ms <= 0) return "segera";
  const hrs = Math.floor(ms / 3_600_000);
  if (hrs >= 1) return `~${hrs} jam`;
  return `~${Math.max(1, Math.floor(ms / 60_000))} menit`;
}

export default function ProjectBar({
  jobId,
  project,
  onChange,
}: {
  jobId: string;
  project: Project;
  onChange: (p: Project) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(project.title);
  const [busy, setBusy] = useState(false);

  async function saveTitle() {
    setBusy(true);
    try {
      const updated = await patchProject(jobId, { title });
      onChange(updated);
      setEditing(false);
    } finally {
      setBusy(false);
    }
  }

  async function markSaved() {
    setBusy(true);
    try {
      const updated = await patchProject(jobId, { saved: true });
      onChange(updated);
    } finally {
      setBusy(false);
    }
  }

  const left = timeLeft(project.expires_at);

  return (
    <div className="mb-6 rounded-2xl border border-line bg-ink-800 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {/* Judul + rename */}
        <div className="flex min-w-0 items-center gap-2">
          {editing ? (
            <>
              <input
                autoFocus
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && saveTitle()}
                className="w-64 rounded-lg border border-line bg-ink-900 px-3 py-1.5 text-sm text-white outline-none focus:border-brand-to"
              />
              <button
                onClick={saveTitle}
                disabled={busy}
                className="rounded-lg bg-brand-gradient px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-40"
              >
                {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : "OK"}
              </button>
            </>
          ) : (
            <>
              <h2 className="truncate text-base font-semibold text-white">
                {project.title}
              </h2>
              <button
                onClick={() => {
                  setTitle(project.title);
                  setEditing(true);
                }}
                title="Ganti nama project"
                className="shrink-0 rounded-md p-1 text-white/40 transition hover:text-white"
              >
                <Pencil className="h-3.5 w-3.5" />
              </button>
            </>
          )}
        </div>

        {/* Status simpan / tombol simpan */}
        {project.saved ? (
          <span className="flex items-center gap-1.5 rounded-lg bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-300">
            <ShieldCheck className="h-4 w-4" /> Tersimpan
          </span>
        ) : (
          <button
            onClick={markSaved}
            disabled={busy}
            className="flex items-center gap-1.5 rounded-lg bg-brand-gradient px-4 py-1.5 text-xs font-semibold text-white shadow-glow transition hover:opacity-90 disabled:opacity-40"
          >
            {busy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Save className="h-3.5 w-3.5" />
            )}
            Simpan Project
          </button>
        )}
      </div>

      {/* Peringatan auto-hapus */}
      {!project.saved && (
        <div className="mt-3 flex items-start gap-2 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-300/90">
          <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            Project ini <b>terhapus otomatis dalam {left ?? "24 jam"}</b> jika tidak
            disimpan. Klik <b>Simpan Project</b> kalau hasilnya penting.
          </span>
        </div>
      )}
    </div>
  );
}
