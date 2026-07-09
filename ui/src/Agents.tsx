import type { AgentSpec, AuditRecord } from "./types";
import { Sparkline, TierBadge } from "./shared";

function activityBuckets(records: AuditRecord[], agentId: string): number[] {
  // Twelve five-minute buckets covering the last hour, oldest first.
  const buckets = new Array<number>(12).fill(0);
  const now = Date.now();
  for (const record of records) {
    if (record.agent_id !== agentId) continue;
    const age = now - new Date(record.timestamp).getTime();
    if (age < 0 || age >= 60 * 60 * 1000) continue;
    const bucket = 11 - Math.floor(age / (5 * 60 * 1000));
    buckets[bucket] += 1;
  }
  return buckets;
}

function AgentCard({ agent, records }: { agent: AgentSpec; records: AuditRecord[] }) {
  const mine = records.filter((record) => record.agent_id === agent.id);
  const denied = mine.filter((record) => record.disposition === "deny").length;
  return (
    <div className="rounded-md border border-edge bg-panel p-4">
      <div className="flex items-center justify-between">
        <span className="font-mono text-sm text-ink">{agent.id}</span>
        <TierBadge tier={agent.tier} />
      </div>
      <dl className="mt-3 space-y-1.5 text-xs">
        <div className="flex justify-between">
          <dt className="text-ink-faint">owner</dt>
          <dd className="font-mono text-ink-muted">{agent.owner}</dd>
        </div>
        <div className="flex justify-between">
          <dt className="text-ink-faint">credentials</dt>
          <dd className="font-mono text-ink-muted">{agent.credentials ?? "—"}</dd>
        </div>
      </dl>
      <div className="mt-3">
        <div className="text-[11px] uppercase tracking-wider text-ink-faint">allowed tools</div>
        <div className="mt-1 flex flex-wrap gap-1">
          {agent.allowed_tools.length === 0 && (
            <span className="text-xs text-ink-faint">none — grants are explicit</span>
          )}
          {agent.allowed_tools.map((tool) => (
            <span
              key={tool}
              className="rounded border border-edge bg-raised px-1.5 py-0.5 font-mono text-[11px] text-ink-muted"
            >
              {tool}
            </span>
          ))}
        </div>
      </div>
      <div className="mt-3 flex items-end justify-between">
        <div>
          <div className="text-[11px] uppercase tracking-wider text-ink-faint">
            activity · last hour
          </div>
          <Sparkline values={activityBuckets(records, agent.id)} />
        </div>
        <div className="text-right font-mono text-xs text-ink-muted tabular-nums">
          <div>{mine.length} evaluations</div>
          <div>{denied} denied</div>
        </div>
      </div>
    </div>
  );
}

export function Agents({
  agents,
  records,
}: {
  agents: AgentSpec[];
  records: AuditRecord[];
}) {
  return (
    <div>
      <p className="text-xs text-ink-faint">
        You don't exist unless you're registered: unregistered agents are denied before policy
        is even consulted.
      </p>
      <div className="mt-4 grid gap-3 md:grid-cols-2 lg:grid-cols-3">
        {agents.map((agent) => (
          <AgentCard key={agent.id} agent={agent} records={records} />
        ))}
      </div>
    </div>
  );
}
