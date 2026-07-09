import { useState } from "react";
import type { AuditRecord } from "./types";
import { DISPOSITIONS, DispositionBadge, StatTile, formatTime, shortDigest } from "./shared";

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[11px] uppercase tracking-wider text-ink-faint">{label}</dt>
      <dd className="font-mono text-xs text-ink-muted break-words">{value}</dd>
    </div>
  );
}

function FeedRow({ record, fresh }: { record: AuditRecord; fresh: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <li
      className={`border-b border-edge last:border-b-0 ${fresh ? "feed-enter" : ""}`}
      style={{ borderLeft: `2px solid ${DISPOSITIONS[record.disposition].color}` }}
    >
      <button
        type="button"
        onClick={() => setOpen(!open)}
        className="grid w-full grid-cols-[72px_150px_minmax(110px,0.6fr)_minmax(130px,0.7fr)_2fr] items-baseline gap-3 px-3 py-2 text-left hover:bg-raised/60"
      >
        <span className="font-mono text-xs text-ink-faint tabular-nums">
          {formatTime(record.timestamp)}
        </span>
        <DispositionBadge value={record.disposition} />
        <span className="truncate font-mono text-xs text-ink">{record.agent_id}</span>
        <span className="truncate font-mono text-xs text-ink-muted">{record.tool}</span>
        <span className="truncate text-xs text-ink-muted">{record.reason}</span>
      </button>
      {open && (
        <dl className="grid grid-cols-2 gap-x-6 gap-y-2 border-t border-edge/60 bg-raised/40 px-4 py-3 sm:grid-cols-4">
          <Detail label="reason" value={record.reason} />
          <Detail
            label="matched rules"
            value={record.matched_rules.length ? record.matched_rules.join(", ") : "none"}
          />
          <Detail
            label="policy"
            value={`v${record.policy_version ?? "?"} · ${shortDigest(record.policy_digest)}`}
          />
          <Detail label="tier" value={record.tier ?? "—"} />
          <Detail label="session" value={record.session_id ?? "—"} />
          <Detail label="latency" value={`${record.latency_ms.toFixed(2)} ms`} />
          <Detail label="params digest" value={shortDigest(record.params_digest)} />
          <Detail
            label="approval"
            value={
              record.approval_outcome ??
              (record.approval_request_id ? `held · ${record.approval_request_id.slice(0, 12)}` : "—")
            }
          />
        </dl>
      )}
    </li>
  );
}

export function LiveFeed({
  records,
  freshIds,
}: {
  records: AuditRecord[];
  freshIds: Set<string>;
}) {
  // Resolution records (approval_outcome set) re-describe an evaluation the
  // feed already counted; they stay visible in the list but count nothing.
  const evaluations = records.filter((record) => record.approval_outcome === null);
  const counts = { allow: 0, allow_with_flag: 0, require_approval: 0, deny: 0 };
  for (const record of evaluations) counts[record.disposition] += 1;

  return (
    <div>
      <div className="flex gap-3">
        <StatTile label="evaluations" value={evaluations.length} />
        <StatTile label="allowed" value={counts.allow} accent={DISPOSITIONS.allow.color} />
        <StatTile label="denied" value={counts.deny} accent={DISPOSITIONS.deny.color} />
        <StatTile
          label="held"
          value={counts.require_approval}
          accent={DISPOSITIONS.require_approval.color}
        />
        <StatTile
          label="flagged"
          value={counts.allow_with_flag}
          accent={DISPOSITIONS.allow_with_flag.color}
        />
      </div>
      <ul className="mt-4 rounded-md border border-edge bg-panel">
        {records.length === 0 && (
          <li className="px-4 py-8 text-center text-sm text-ink-faint">
            No evaluations yet. Point an agent at the gate and they will stream in here.
          </li>
        )}
        {[...records].reverse().map((record) => (
          <FeedRow key={record.event_id} record={record} fresh={freshIds.has(record.event_id)} />
        ))}
      </ul>
    </div>
  );
}
