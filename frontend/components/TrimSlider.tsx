"use client";

// Slider dual-handle untuk trim start/end. Dibuat dari pointer event mentah
// (bukan <input range> ganda) supaya kedua handle bisa berbagi satu track dan
// tidak saling menimpa. Nilai dalam detik; menjepit start < end dengan jarak
// minimum agar rentang tak pernah nol/negatif.

import { useCallback, useRef } from "react";

type Props = {
  duration: number;        // durasi total sumber (detik)
  start: number;
  end: number;
  minGap?: number;         // jarak minimum start↔end (detik)
  onChange: (start: number, end: number) => void;
  // Dipanggil saat handle dilepas (pointerup) — untuk seek preview sekali saja.
  onCommit?: (which: "start" | "end", value: number) => void;
};

function fmt(sec: number): string {
  if (!isFinite(sec)) return "–";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function TrimSlider({
  duration,
  start,
  end,
  minGap = 0.5,
  onChange,
  onCommit,
}: Props) {
  const trackRef = useRef<HTMLDivElement>(null);
  const dragging = useRef<"start" | "end" | null>(null);

  // posisi klien-x → detik pada track.
  const posToSec = useCallback(
    (clientX: number): number => {
      const el = trackRef.current;
      if (!el || duration <= 0) return 0;
      const rect = el.getBoundingClientRect();
      const ratio = (clientX - rect.left) / rect.width;
      return Math.max(0, Math.min(duration, ratio * duration));
    },
    [duration],
  );

  const onPointerDown = (which: "start" | "end") => (e: React.PointerEvent) => {
    e.preventDefault();
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    dragging.current = which;
  };

  const onPointerMove = (e: React.PointerEvent) => {
    if (!dragging.current) return;
    const sec = Math.round(posToSec(e.clientX) * 10) / 10;
    if (dragging.current === "start") {
      onChange(Math.min(sec, end - minGap), end);
    } else {
      onChange(start, Math.max(sec, start + minGap));
    }
  };

  const onPointerUp = (e: React.PointerEvent) => {
    const which = dragging.current;
    dragging.current = null;
    if (which && onCommit) {
      onCommit(which, which === "start" ? start : end);
    }
    try {
      (e.target as HTMLElement).releasePointerCapture(e.pointerId);
    } catch {
      /* pointer sudah lepas */
    }
  };

  const pct = (v: number) => (duration > 0 ? (v / duration) * 100 : 0);
  const startPct = pct(start);
  const endPct = pct(end);

  return (
    <div className="select-none">
      <div
        ref={trackRef}
        className="relative h-2 w-full rounded-full bg-ink-900"
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
      >
        {/* rentang terpilih */}
        <div
          className="absolute h-full rounded-full bg-brand-gradient"
          style={{ left: `${startPct}%`, width: `${endPct - startPct}%` }}
        />
        {/* handle start */}
        <button
          type="button"
          onPointerDown={onPointerDown("start")}
          aria-label="Geser awal"
          className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 cursor-grab rounded-full border-2 border-white bg-brand-to shadow-glow transition active:cursor-grabbing active:scale-110"
          style={{ left: `${startPct}%` }}
        />
        {/* handle end */}
        <button
          type="button"
          onPointerDown={onPointerDown("end")}
          aria-label="Geser akhir"
          className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 cursor-grab rounded-full border-2 border-white bg-brand-to shadow-glow transition active:cursor-grabbing active:scale-110"
          style={{ left: `${endPct}%` }}
        />
      </div>
      <div className="mt-2 flex justify-between text-[11px] tabular-nums text-white/40">
        <span>0:00</span>
        <span className="text-brand-to">
          {fmt(start)} – {fmt(end)} ({fmt(end - start)})
        </span>
        <span>{fmt(duration)}</span>
      </div>
    </div>
  );
}
