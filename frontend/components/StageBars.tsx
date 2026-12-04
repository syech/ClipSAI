// Bar progress per-tahap pipeline. Rentang persen tiap tahap mengikuti panggilan
// progress() di app.py, jadi isi tiap bar diturunkan dari persen keseluruhan —
// backend tidak perlu diubah.

import { Check, Loader2 } from "lucide-react";

export type Stage = { label: string; from: number; to: number };

// Harus selaras dengan progress() di app.py.
export const STAGES: Stage[] = [
  { label: "Menyiapkan video sumber", from: 0, to: 10 },
  { label: "Transkripsi audio", from: 10, to: 25 },
  { label: "AI menganalisis momen viral", from: 25, to: 65 },
  { label: "Memotong klip", from: 65, to: 80 },
  { label: "Face tracking & render", from: 80, to: 100 },
];

// Rentang audio mengikuti progress() di process_audio_pipeline (app.py).
export const AUDIO_STAGES: Stage[] = [
  { label: "Menyiapkan & mengekstrak audio", from: 0, to: 20 },
  { label: "Membersihkan audio (noise & filler)", from: 20, to: 40 },
  { label: "Transkripsi audio", from: 40, to: 60 },
  { label: "AI mencari momen viral", from: 60, to: 80 },
  { label: "Memotong klip audio", from: 80, to: 100 },
];

export default function StageBars({ percent, stages = STAGES }: { percent: number; stages?: Stage[] }) {
  return (
    <div className="space-y-2.5">
      {stages.map((s, i) => {
        const span = s.to - s.from;
        const fill = Math.max(0, Math.min(1, (percent - s.from) / span));
        const done = percent >= s.to;
        const active = percent >= s.from && percent < s.to;
        const pct = Math.round(fill * 100);

        return (
          <div
            key={s.label}
            className={[
              "rounded-xl border px-4 py-3 transition",
              done
                ? "border-brand-to/40 bg-brand-to/5"
                : active
                  ? "border-brand-to/60 bg-brand-to/10 shadow-glow"
                  : "border-line bg-ink-900",
            ].join(" ")}
          >
            <div className="flex items-center gap-3">
              <span
                className={[
                  "flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition",
                  done
                    ? "bg-brand-to text-white"
                    : active
                      ? "bg-brand-to/20 text-brand-to"
                      : "bg-ink-700 text-white/30",
                ].join(" ")}
              >
                {done ? (
                  <Check className="h-3.5 w-3.5" />
                ) : active ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <span className="text-xs font-bold tabular-nums">{i + 1}</span>
                )}
              </span>
              <span
                className={[
                  "flex-1 text-sm font-medium leading-snug transition",
                  done || active ? "text-white/90" : "text-white/40",
                ].join(" ")}
              >
                {s.label}
              </span>
              <span
                className={[
                  "shrink-0 text-sm font-bold tabular-nums transition",
                  active ? "text-brand-to" : done ? "text-white/70" : "text-white/30",
                ].join(" ")}
              >
                {pct}%
              </span>
            </div>
            {active && (
              <div className="mt-2.5 h-1.5 overflow-hidden rounded-full bg-ink-700">
                <div
                  className="h-full rounded-full bg-brand-gradient transition-[width] duration-500 ease-out"
                  style={{ width: `${pct}%` }}
                />
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
