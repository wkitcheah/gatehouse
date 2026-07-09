import type { Limit, ParamConstraint, PolicyDoc, Rule, TestReport } from "./types";
import { DispositionBadge, Section, shortDigest } from "./shared";

function constraintText(name: string, constraint: ParamConstraint): string {
  const parts: string[] = [];
  if (constraint.min !== null) parts.push(`≥ ${constraint.min}`);
  if (constraint.max !== null) parts.push(`≤ ${constraint.max}`);
  if (constraint.allowed) parts.push(`in [${constraint.allowed.join(", ")}]`);
  if (constraint.pattern) parts.push(`~ /${constraint.pattern}/`);
  return `${name} ${parts.join(", ")}`;
}

function limitText(limit: Limit): string {
  if (limit.max_calls !== null) return `≤ ${limit.max_calls} calls / ${limit.per}`;
  return `Σ ${limit.cumulative} ≤ ${limit.max} / ${limit.per}`;
}

function ruleConditions(rule: Rule): string[] {
  const conditions: string[] = [];
  for (const [name, constraint] of Object.entries(rule.where)) {
    conditions.push(`where ${constraintText(name, constraint)}`);
  }
  for (const [name, constraint] of Object.entries(rule.params)) {
    conditions.push(constraintText(name, constraint));
  }
  for (const limit of rule.limits) {
    conditions.push(limitText(limit));
  }
  return conditions;
}

function RuleRow({ rule }: { rule: Rule }) {
  const conditions = ruleConditions(rule);
  return (
    <tr className="border-t border-edge/60 align-top">
      <td className="py-2 pr-4 font-mono text-xs text-ink">{rule.id}</td>
      <td className="py-2 pr-4 font-mono text-xs text-ink-muted">{rule.agents.join(", ")}</td>
      <td className="py-2 pr-4 font-mono text-xs text-ink-muted">{rule.tools.join(", ")}</td>
      <td className="py-2 pr-4">
        <DispositionBadge value={rule.disposition} />
      </td>
      <td className="py-2 pr-4 font-mono text-xs text-ink-muted">
        {conditions.length === 0 ? "—" : conditions.map((line) => <div key={line}>{line}</div>)}
      </td>
      <td className="py-2">
        <DispositionBadge value={rule.on_breach} />
      </td>
    </tr>
  );
}

function TestsPanel({ reports }: { reports: TestReport[] }) {
  if (reports.length === 0) {
    return (
      <div className="rounded-md border border-edge bg-panel px-4 py-6 text-center text-sm text-ink-faint">
        No policy tests found. Policies without tests are policies waiting to be bypassed.
      </div>
    );
  }
  return (
    <div className="space-y-3">
      {reports.map((report) => {
        const passed = report.scenarios.filter((scenario) => scenario.passed).length;
        return (
          <div key={report.file} className="rounded-md border border-edge bg-panel p-4">
            <div className="flex items-center justify-between">
              <span className="font-mono text-xs text-ink">{report.file}</span>
              <span className="font-mono text-xs text-ink-muted tabular-nums">
                {passed}/{report.scenarios.length} passing
              </span>
            </div>
            {report.error && (
              <p className="mt-2 text-xs" style={{ color: "var(--color-deny)" }}>
                could not run: {report.error}
              </p>
            )}
            <ul className="mt-2 space-y-1">
              {report.scenarios.map((scenario) => (
                <li key={scenario.name} className="flex items-start gap-2 text-xs">
                  <span
                    aria-hidden
                    className="mt-1 inline-block h-2 w-2 shrink-0 rounded-full"
                    style={{
                      backgroundColor: scenario.passed
                        ? "var(--color-allow)"
                        : "var(--color-deny)",
                    }}
                  />
                  <div>
                    <span className="text-ink-muted">
                      {scenario.passed ? "pass" : "FAIL"} · {scenario.name}
                    </span>
                    {!scenario.passed && scenario.failure && (
                      <div className="text-ink-faint">{scenario.failure}</div>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </div>
  );
}

export function Policies({
  policy,
  tests,
}: {
  policy: PolicyDoc | null;
  tests: TestReport[];
}) {
  if (!policy) {
    return <p className="text-sm text-ink-faint">Loading policy…</p>;
  }
  return (
    <div>
      <div className="flex items-baseline gap-4 font-mono text-xs text-ink-muted">
        <span className="text-sm text-ink">{policy.name ?? "policy"}</span>
        <span>v{policy.version}</span>
        <span>digest {shortDigest(policy.digest)}</span>
        <span>{policy.rules.length} rules</span>
      </div>

      <Section title="rules (read-only)">
        <div className="overflow-x-auto rounded-md border border-edge bg-panel px-4 pb-2">
          <table className="w-full">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wider text-ink-faint">
                <th className="py-2 pr-4 font-medium">rule</th>
                <th className="py-2 pr-4 font-medium">agents</th>
                <th className="py-2 pr-4 font-medium">tools</th>
                <th className="py-2 pr-4 font-medium">grants</th>
                <th className="py-2 pr-4 font-medium">conditions & limits</th>
                <th className="py-2 font-medium">on breach</th>
              </tr>
            </thead>
            <tbody>
              {policy.rules.map((rule) => (
                <RuleRow key={rule.id} rule={rule} />
              ))}
            </tbody>
          </table>
        </div>
      </Section>

      <Section title="policy tests">
        <TestsPanel reports={tests} />
      </Section>
    </div>
  );
}
