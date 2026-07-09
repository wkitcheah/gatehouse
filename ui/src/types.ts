export type Disposition = "allow" | "allow_with_flag" | "require_approval" | "deny";

export interface AuditRecord {
  event_id: string;
  timestamp: string;
  agent_id: string;
  tool: string;
  params_digest: string;
  disposition: Disposition;
  reason: string;
  matched_rules: string[];
  tier: string | null;
  session_id: string | null;
  limit_contributions: Record<string, number>;
  approval_outcome: string | null;
  approval_request_id: string | null;
  policy_version: string | null;
  policy_digest: string | null;
  latency_ms: number;
}

export interface HeldEvaluation {
  agent_id: string;
  tool: string;
  reason: string;
  tier: string | null;
  session_id: string | null;
}

export interface ApprovalRequest {
  id: string;
  evaluation: HeldEvaluation;
  params: Record<string, unknown>;
  created_at: string;
  expires_at: string;
  status: string;
}

export interface AgentSpec {
  id: string;
  owner: string;
  tier: string;
  allowed_tools: string[];
  credentials: string | null;
  description: string | null;
}

export interface ParamConstraint {
  min: number | null;
  max: number | null;
  allowed: (string | number)[] | null;
  pattern: string | null;
}

export interface Limit {
  max_calls: number | null;
  cumulative: string | null;
  max: number | null;
  per: string;
}

export interface Rule {
  id: string;
  description: string | null;
  agents: string[];
  tools: string[];
  disposition: Disposition;
  where: Record<string, ParamConstraint>;
  params: Record<string, ParamConstraint>;
  limits: Limit[];
  on_breach: Disposition;
  reason: string | null;
}

export interface PolicyDoc {
  version: string;
  name: string | null;
  tools: Record<string, { mutating: boolean; description: string | null }>;
  rules: Rule[];
  digest: string;
}

export interface ScenarioOutcome {
  name: string;
  passed: boolean;
  failure: string | null;
  expected: string;
  got: string;
}

export interface TestReport {
  file: string;
  error: string | null;
  scenarios: ScenarioOutcome[];
}

export type ServerMessage =
  | { type: "audit_record"; record: AuditRecord }
  | { type: "approvals"; pending: ApprovalRequest[] }
  | { type: "watch_error"; detail: string };
