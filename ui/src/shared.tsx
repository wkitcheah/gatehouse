import type { Disposition } from "./types";

export const DISPOSITIONS: Record<Disposition, { color: string; label: string }> = {
  allow: { color: "var(--color-allow)", label: "allow" },
  allow_with_flag: { color: "var(--color-flagged)", label: "allow_with_flag" },
  require_approval: { color: "var(--color-held)", label: "require_approval" },
  deny: { color: "var(--color-deny)", label: "deny" },
};

/** Status is never color alone: the badge always carries its word. */
export function DispositionBadge({ value }: { value: Disposition }) {
  const spec = DISPOSITIONS[value];
  return (
    <span className="inline-flex items-center gap-1.5 font-mono text-xs text-ink">
      <span
        aria-hidden
        className="inline-block h-2 w-2 rounded-full"
        style={{ backgroundColor: spec.color }}
      />
      {spec.label}
    </span>
  );
}

export function TierBadge({ tier }: { tier: string | null }) {
  if (!tier) return null;
  return (
    <span className="rounded border border-edge bg-raised px-1.5 py-0.5 font-mono text-[11px] text-ink-muted">
      {tier}
    </span>
  );
}

export function StatTile({
  label,
  value,
  accent,
}: {
  label: string;
  value: number;
  accent?: string;
}) {
  return (
    <div className="flex-1 rounded-md border border-edge bg-panel px-4 py-3">
      <div className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-ink-faint">
        {accent && (
          <span
            aria-hidden
            className="inline-block h-1.5 w-1.5 rounded-full"
            style={{ backgroundColor: accent }}
          />
        )}
        {label}
      </div>
      <div className="mt-1 font-mono text-2xl text-ink tabular-nums">{value}</div>
    </div>
  );
}

/** Single-series activity line: 2px stroke, no legend — the label names it. */
export function Sparkline({ values }: { values: number[] }) {
  const width = 120;
  const height = 28;
  const peak = Math.max(1, ...values);
  const step = width / Math.max(1, values.length - 1);
  const points = values
    .map((value, index) => {
      const x = index * step;
      const y = height - 3 - (value / peak) * (height - 6);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return (
    <svg width={width} height={height} role="img" aria-label="activity, last hour">
      <polyline
        points={points}
        fill="none"
        stroke="var(--color-ink-muted)"
        strokeWidth="2"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-6">
      <h2 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-ink-faint">
        {title}
      </h2>
      {children}
    </section>
  );
}

export function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour12: false });
}

export function shortDigest(digest: string | null): string {
  return digest ? digest.slice(0, 12) : "—";
}
