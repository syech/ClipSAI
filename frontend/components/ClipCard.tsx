"use client";

// Kartu satu klip hasil: preview video, badge skor, judul, alasan,
// tombol copy caption & download.

import { useState } from "react";
import Link from "next/link";
import { Download, Copy, Check, Pencil } from "lucide-react";
import type { Clip } from "@/lib/api";

// Warna badge berdasarkan skor viral (0-100).
function scoreTone(score: number): string {
  if (score >= 80) return "bg-emerald-500/15 text-emerald-300";
  if (score >= 60) return "bg-brand-to/15 text-brand-to";
  return "bg-white/10 text-white/60";
}

export default function ClipCard({
  clip,
  src,
  jobId,
}: {
  clip: Clip;
  src: string;
  jobId: string;
}) {
  const [copied, setCopied] = useState(false);

  async function copyCaption() {
    if (!clip.caption) return;
    try {
      await navigator.clipboard.writeText(clip.caption);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard bisa gagal di konteks non-secure; abaikan diam-diam
    }
  }

  return (
    <div className="flex flex-col overflow-hidden rounded-2xl border border-line bg-ink-800">
      {/* Preview video 9:16 */}
      <div className="relative aspect-[9/16] bg-black">
        <video
          src={src}
          controls
          preload="metadata"
          className="h-full w-full object-contain"
        />
        <span
          className={[
            "absolute left-2 top-2 rounded-md px-2 py-1 text-xs font-bold tabular-nums backdrop-blur",
            scoreTone(clip.score),
          ].join(" ")}
        >
          {clip.score}
        </span>
      </div>

      {/* Meta */}
      <div className="flex flex-1 flex-col p-4">
        <div className="flex items-start gap-2">
          <h3 className="line-clamp-2 flex-1 text-sm font-semibold text-white">
            {clip.title}
          </h3>
          <Link
            href={`/editor/${jobId}/${clip.id}`}
            title="Edit klip"
            className="shrink-0 rounded-md border border-line p-1.5 text-white/50 transition hover:border-brand-to hover:text-brand-to"
          >
            <Pencil className="h-3.5 w-3.5" />
          </Link>
        </div>
        {clip.reason && (
          <p className="mt-1 line-clamp-2 text-xs text-white/45">{clip.reason}</p>
        )}

        <div className="mt-4 flex gap-2">
          <a
            href={src}
            download
            className="flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-brand-gradient py-2 text-xs font-semibold text-white transition hover:opacity-90"
          >
            <Download className="h-3.5 w-3.5" /> Download
          </a>
          <button
            onClick={copyCaption}
            disabled={!clip.caption}
            title={clip.caption ? "Salin caption" : "Tidak ada caption"}
            className="flex items-center justify-center gap-1.5 rounded-lg border border-line bg-ink-900 px-3 py-2 text-xs text-white/70 transition hover:border-white/20 hover:text-white disabled:opacity-40"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-400" /> Tersalin
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" /> Caption
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
