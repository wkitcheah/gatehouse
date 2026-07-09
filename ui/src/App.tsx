import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type {
  AgentSpec,
  ApprovalRequest,
  AuditRecord,
  PolicyDoc,
  ServerMessage,
  TestReport,
} from "./types";
import { LiveFeed } from "./LiveFeed";
import { Approvals } from "./Approvals";
import { Agents } from "./Agents";
import { Policies } from "./Policies";
import { shortDigest } from "./shared";

const TABS = ["Live feed", "Approvals", "Agents", "Policies"] as const;
type Tab = (typeof TABS)[number];

const KEEP_RECORDS = 500;

export default function App() {
  const [tab, setTab] = useState<Tab>("Live feed");
  const [records, setRecords] = useState<AuditRecord[]>([]);
  const [freshIds, setFreshIds] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState<ApprovalRequest[]>([]);
  const [agents, setAgents] = useState<AgentSpec[]>([]);
  const [policy, setPolicy] = useState<PolicyDoc | null>(null);
  const [tests, setTests] = useState<TestReport[]>([]);
  const [connected, setConnected] = useState(false);
  const socketRef = useRef<WebSocket | null>(null);

  const refreshApprovals = useCallback(() => {
    api.approvals().then(setPending).catch(() => undefined);
  }, []);

  useEffect(() => {
    api.records().then(setRecords).catch(() => undefined);
    api.registry().then((registry) => setAgents(registry.agents)).catch(() => undefined);
    api.policy().then(setPolicy).catch(() => undefined);
    api.tests().then(setTests).catch(() => undefined);
    refreshApprovals();
  }, [refreshApprovals]);

  useEffect(() => {
    let closed = false;

    const connect = () => {
      const protocol = location.protocol === "https:" ? "wss:" : "ws:";
      const socket = new WebSocket(`${protocol}//${location.host}/ws`);
      socketRef.current = socket;

      socket.onopen = () => setConnected(true);
      socket.onmessage = (event) => {
        const message = JSON.parse(event.data as string) as ServerMessage;
        if (message.type === "audit_record") {
          setRecords((current) => [...current, message.record].slice(-KEEP_RECORDS));
          setFreshIds((current) => new Set(current).add(message.record.event_id));
        } else if (message.type === "approvals") {
          setPending(message.pending);
        }
      };
      socket.onclose = () => {
        setConnected(false);
        if (!closed) setTimeout(connect, 2000);
      };
    };

    connect();
    return () => {
      closed = true;
      socketRef.current?.close();
    };
  }, []);

  return (
    <div className="min-h-screen bg-surface font-sans text-ink antialiased">
      <header className="border-b border-edge bg-panel">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3">
          <div className="flex items-baseline gap-3">
            <h1 className="text-sm font-bold uppercase tracking-[0.2em] text-ink">Gatehouse</h1>
            <span className="text-[11px] text-ink-faint">runtime policy gate</span>
          </div>
          <div className="flex items-center gap-4 font-mono text-[11px] text-ink-faint">
            {policy && (
              <span>
                policy v{policy.version} · {shortDigest(policy.digest)}
              </span>
            )}
            <span className="inline-flex items-center gap-1.5">
              <span
                aria-hidden
                className="inline-block h-1.5 w-1.5 rounded-full"
                style={{
                  backgroundColor: connected ? "var(--color-allow)" : "var(--color-deny)",
                }}
              />
              {connected ? "live" : "reconnecting"}
            </span>
          </div>
        </div>
        <nav className="mx-auto flex max-w-6xl gap-1 px-4">
          {TABS.map((name) => (
            <button
              key={name}
              type="button"
              onClick={() => {
                setTab(name);
                if (name === "Live feed") setFreshIds(new Set());
              }}
              className={`relative rounded-t px-3 py-2 text-xs ${
                tab === name
                  ? "bg-surface font-semibold text-ink"
                  : "text-ink-muted hover:text-ink"
              }`}
            >
              {name}
              {name === "Approvals" && pending.length > 0 && (
                <span
                  className="ml-1.5 rounded-full px-1.5 py-0.5 font-mono text-[10px] font-bold text-white"
                  style={{ backgroundColor: "var(--color-held)" }}
                >
                  {pending.length}
                </span>
              )}
            </button>
          ))}
        </nav>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-4">
        {tab === "Live feed" && <LiveFeed records={records} freshIds={freshIds} />}
        {tab === "Approvals" && <Approvals pending={pending} onResolved={refreshApprovals} />}
        {tab === "Agents" && <Agents agents={agents} records={records} />}
        {tab === "Policies" && <Policies policy={policy} tests={tests} />}
      </main>
    </div>
  );
}
