// Indikator langkah wizard: Upload → Settings → Process → Hasil.

const STEPS = ["Upload", "Settings", "Process", "Hasil"];

export default function Stepper({ active }: { active: number }) {
  return (
    <div className="mx-auto mb-10 flex max-w-md items-center justify-center gap-2">
      {STEPS.map((label, i) => {
        const done = i < active;
        const current = i === active;
        return (
          <div key={label} className="flex items-center gap-2">
            <div className="flex items-center gap-2">
              <span
                className={[
                  "flex h-6 w-6 items-center justify-center rounded-full text-xs font-semibold transition",
                  current
                    ? "bg-brand-gradient text-white shadow-glow"
                    : done
                      ? "bg-brand-to/20 text-brand-to"
                      : "bg-ink-700 text-white/30",
                ].join(" ")}
              >
                {i + 1}
              </span>
              <span
                className={[
                  "text-xs font-medium transition",
                  current ? "text-white" : "text-white/35",
                ].join(" ")}
              >
                {label}
              </span>
            </div>
            {i < STEPS.length - 1 && (
              <span className="h-px w-6 bg-line" aria-hidden />
            )}
          </div>
        );
      })}
    </div>
  );
}
