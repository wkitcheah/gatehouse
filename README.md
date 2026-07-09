# Gatehouse

**A runtime policy gate for AI agents.**

Gatehouse sits between an AI agent and its tools. Every action the agent
proposes — a tool call, an API invocation — is intercepted and evaluated
against declarative policy *before* it executes. Every evaluation resolves to
one binding disposition:

| Disposition | Meaning |
| --- | --- |
| `allow` | The action proceeds. |
| `deny` | The action is blocked, with a reason. |
| `require_approval` | The action is held until a human approves it. |
| `allow_with_flag` | The action proceeds, but is marked for monitoring. |

Every evaluation is written to a structured audit log. The default posture is
**deny by default, explicit allow, every disposition explainable**.

> **Status:** under active development toward v0.1.0. Interfaces may change
> without notice until then.

## License

MIT
