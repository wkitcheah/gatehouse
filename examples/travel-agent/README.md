# Travel-agent demo

A scripted agent books fictional flights and hotels through mock MCP tools,
with Gatehouse gating every call. The script walks all four dispositions:
a permitted search (**allow**), a booking over the price cap (**deny**, with
the reason), a booking to a watchlisted destination (**allow_with_flag**),
and a cancellation (**require_approval** — the terminal blocks until you
decide).

No LLM and no network: everything is local and fictional.

## Run it

From the repository root, with the extras installed
(`pip install -e ".[mcp,ui]"`):

```bash
# Terminal 1 — the dashboard
cd examples/travel-agent
gatehouse ui -p policy.yaml -r agents.yaml --tests . \
    --log gatehouse-audit.jsonl --queue gatehouse-approvals

# Terminal 2 — the agent
cd examples/travel-agent
python agent.py
```

When the agent reaches the cancellation it stops and waits. Open the
dashboard's **Approvals** tab (http://127.0.0.1:8422), read the request —
full parameters, reason, TTL counting down — and click **Approve**. The
terminal proceeds instantly. That round trip is the whole point.

Prefer the CLI? `gatehouse approvals --queue gatehouse-approvals --log
gatehouse-audit.jsonl` lists the held action; `gatehouse approve <id> ...`
resolves it.

## What to look at afterwards

- **Live feed** — the four dispositions, color-coded, each expandable to
  the matched rules and the exact policy digest that decided it.
- **Policies** — the rules as data, plus the scenario tests in
  `travel.test.yaml` (also runnable as `gatehouse test .`), including the
  salami-slicing case: four $490 bookings pass, the fifth crosses the
  $2,000 session budget and is denied.
- **The audit log** — `gatehouse audit tail --log gatehouse-audit.jsonl`:
  every decision above, attributable to the policy version and digest that
  made it, including who approved the cancellation and how long it took.

## Files

| File | Role |
| --- | --- |
| `agent.py` | The scripted agent; starts the gated proxy itself. |
| `travel_server.py` | Mock MCP tool server (fictional airlines and hotels). |
| `policy.yaml` | The rules: budget caps, session limits, watchlist, approvals. |
| `agents.yaml` | The registry: who the agents are and what they may touch. |
| `travel.test.yaml` | Scenario tests for the policy. |
