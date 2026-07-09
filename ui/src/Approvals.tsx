import { useEffect, useState } from "react";
import { api } from "./api";
import type { ApprovalRequest } from "./types";
import { TierBadge } from "./shared";

function remainingSeconds(request: ApprovalRequest, now: number): number {
  return Math.max(0, Math.floor((new Date(request.expires_at).getTime() - now) / 1000));
}

function Countdown({ request, now }: { request: ApprovalRequest; now: number }) {
  const total = Math.max(
    1,
    (new Date(request.expires_at).getTime() - new Date(request.created_at).getTime()) / 1000,
  );
  const left = remainingSeconds(request, now);
  const fraction = left / total;
  return (
    <div>
      <div className="flex items-baseline justify-between text-[11px] text-ink-faint">
        <span className="uppercase tracking-wider">expires in</span>
        <span className="font-mono tabular-nums text-ink-muted">
          {Math.floor(left / 60)}m{String(left % 60).padStart(2, "0")}s
        </span>
      </div>
      <div className="mt-1 h-1 overflow-hidden rounded bg-raised">
        <div
          className="h-full rounded"
          style={{
            width: `${fraction * 100}%`,
            backgroundColor:
              fraction < 0.2 ? "var(--color-deny)" : "var(--color-held)",
          }}
        />
      </div>
    </div>
  );
}

function ApprovalCard({
  request,
  by,
  now,
  onResolved,
}: {
  request: ApprovalRequest;
  by: string;
  now: number;
  onResolved: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");

  const resolve = async (action: "approve" | "deny") => {
    setBusy(true);
    setError(null);
    try {
      await api.resolve(request.id, action, by, note);
      onResolved();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
      setBusy(false);
    }
  };

  return (
    <div className="rounded-md border border-edge bg-panel p-4">
      <div className="flex items-center justify-between gap-3">
        <div className="font-mono text-sm text-ink">
          {request.evaluation.agent_id}
          <span className="text-ink-faint"> → </span>
          {request.evaluation.tool}
        </div>
        <div className="flex items-center gap-2">
          <TierBadge tier={request.evaluation.tier} />
          <span className="font-mono text-[11px] text-ink-faint">{request.id.slice(0, 12)}</span>
        </div>
      </div>

      <p className="mt-2 text-xs text-ink-muted">{request.evaluation.reason}</p>

      <table className="mt-3 w-full text-xs">
        <tbody>
          {Object.entries(request.params).map(([key, value]) => (
            <tr key={key} className="border-t border-edge/60">
              <td className="py-1 pr-4 font-mono text-ink-faint">{key}</td>
              <td className="py-1 font-mono text-ink break-all">{JSON.stringify(value)}</td>
            </tr>
          ))}
          {Object.keys(request.params).length === 0 && (
            <tr className="border-t border-edge/60">
              <td className="py-1 font-mono text-ink-faint">no parameters</td>
            </tr>
          )}
        </tbody>
      </table>

      <div className="mt-3">
        <Countdown request={request} now={now} />
      </div>

      <div className="mt-3 flex items-center gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={() => resolve("approve")}
          className="rounded bg-allow px-3 py-1.5 text-xs font-semibold text-white hover:brightness-110 disabled:opacity-50"
        >
          Approve
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => resolve("deny")}
          className="rounded bg-deny px-3 py-1.5 text-xs font-semibold text-white hover:brightness-110 disabled:opacity-50"
        >
          Deny
        </button>
        <input
          value={note}
          onChange={(event) => setNote(event.target.value)}
          placeholder="note (goes to the audit log)"
          className="min-w-0 flex-1 rounded border border-edge bg-raised px-2 py-1.5 text-xs text-ink placeholder:text-ink-faint focus:outline-none"
        />
      </div>
      {error && <p className="mt-2 text-xs" style={{ color: "var(--color-deny)" }}>{error}</p>}
    </div>
  );
}

export function Approvals({
  pending,
  onResolved,
}: {
  pending: ApprovalRequest[];
  onResolved: () => void;
}) {
  const [by, setBy] = useState(() => localStorage.getItem("gatehouse.by") ?? "operator");
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(tick);
  }, []);

  useEffect(() => {
    localStorage.setItem("gatehouse.by", by);
  }, [by]);

  return (
    <div>
      <div className="flex items-center justify-between">
        <p className="text-xs text-ink-faint">
          Held actions wait here until someone decides. Silence is a no: unresolved requests
          expire and the action does not run.
        </p>
        <label className="flex items-center gap-2 text-xs text-ink-faint">
          deciding as
          <input
            value={by}
            onChange={(event) => setBy(event.target.value)}
            className="w-32 rounded border border-edge bg-raised px-2 py-1 font-mono text-xs text-ink focus:outline-none"
          />
        </label>
      </div>

      <div className="mt-4 grid gap-3 md:grid-cols-2">
        {pending.length === 0 && (
          <div className="rounded-md border border-edge bg-panel px-4 py-8 text-center text-sm text-ink-faint md:col-span-2">
            Nothing waiting for approval.
          </div>
        )}
        {pending.map((request) => (
          <ApprovalCard
            key={request.id}
            request={request}
            by={by}
            now={now}
            onResolved={onResolved}
          />
        ))}
      </div>
    </div>
  );
}
