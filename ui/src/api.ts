import type { AgentSpec, ApprovalRequest, AuditRecord, PolicyDoc, TestReport } from "./types";

async function getJSON<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  return (await response.json()) as T;
}

export const api = {
  records: (limit = 500) => getJSON<AuditRecord[]>(`/api/audit/records?limit=${limit}`),
  registry: () => getJSON<{ agents: AgentSpec[] }>("/api/registry"),
  policy: () => getJSON<PolicyDoc>("/api/policy"),
  approvals: () => getJSON<ApprovalRequest[]>("/api/approvals"),
  tests: () => getJSON<TestReport[]>("/api/tests"),

  async resolve(
    id: string,
    action: "approve" | "deny",
    by: string,
    note: string,
  ): Promise<void> {
    const response = await fetch(`/api/approvals/${id}/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ by, note: note || null }),
    });
    if (!response.ok) {
      const body = (await response.json().catch(() => null)) as { detail?: string } | null;
      throw new Error(body?.detail ?? `${action} failed (${response.status})`);
    }
  },
};
