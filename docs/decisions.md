# Design decisions

A running log of choices that shape Gatehouse's policy semantics. Each entry
records what was decided and why, so the behaviour of the gate is never
folklore.

## 2026-07-09 — Deny by default

An action that no rule covers is denied. There is no "default allow" mode and
none is planned: a governance gate that waves through unrecognized actions is
a logging tool, not a control. When an agent has an autonomy tier, the tier
supplies the default instead (see below) — but the tier itself is an explicit
grant made at registration, so the posture is still "nothing without a
grant".

## 2026-07-09 — Most restrictive candidate wins

When several rules match one action, their dispositions can disagree. The
binding disposition is the most restrictive candidate, on the fixed order:

`allow` < `allow_with_flag` < `require_approval` < `deny`

This makes rule order irrelevant to the outcome, which keeps policy files
mergeable and reviewable: adding a broad allow rule can never silently
override someone else's narrow deny. The reported reason is taken from the
rule that supplied the winning disposition.

## 2026-07-09 — Autonomy tiers are ceilings, not suggestions

An agent's tier caps what any rule may grant it:

- `read_only`: mutating tools are denied, even if a rule allows them.
- `supervised`: mutating tools require approval, even if a rule allows them.
- `governed`: rules apply as written.
- `human_only`: everything requires approval; an explicit deny still denies.

The alternative — letting a specific rule override the tier — would make an
agent's effective authority the union of scattered rule grants, which is
exactly the ambiguity tiers exist to remove. If a supervised agent needs to
book without approval, the honest fix is promoting the agent to `governed`,
which is a visible, reviewable registry change rather than a buried rule.

Tiers also supply the default when no rule matches: `read_only` and
`supervised` allow non-mutating tools outright, `supervised` escalates
mutating ones, `governed` denies (rules are its whole grant), and
`human_only` escalates everything.

## 2026-07-09 — Unknown tools are assumed to be mutating

Tool mutability is declared in the policy's `tools:` section. A tool that is
not declared is treated as mutating. Guessing "harmless" about a tool nobody
described is how read-only agents end up sending emails.

## 2026-07-09 — A constraint that cannot be checked is breached

If a rule constrains a parameter (say `price: {max: 500}`) and the proposed
call omits that parameter — or supplies a value of the wrong type — the
constraint counts as breached and the rule's `on_breach` disposition applies
(deny, unless the rule escalates instead). Treating an unverifiable
constraint as satisfied would let an agent bypass a price cap by simply not
mentioning the price.

## 2026-07-09 — `where` selects, `params` enforces

Parameter clauses on a rule do two different jobs, and conflating them
produces wrong dispositions. Enforcing a price cap means "this rule covers
the call, and the call must obey the limit" — a violation is a breach.
Flagging a watchlist destination means "this rule covers *only* calls to
those destinations" — a booking elsewhere is not a breach, it is simply none
of this rule's business.

The first draft of the engine had only enforcement (`params`), which made the
watchlist rule deny every ordinary booking: the destination allowlist was
read as a constraint and "not on the watchlist" counted as a breach. Rules
now carry both clauses. `where` decides whether the rule applies (a failed or
uncheckable predicate means the rule stays silent); `params` is enforced once
it does (a failed or uncheckable constraint triggers `on_breach`).

The asymmetry around missing parameters is deliberate. In `params`, a missing
parameter is a breach — otherwise omitting the price would bypass the price
cap. In `where`, a missing parameter means "not selected", which is safe
precisely because `where` never grants relief from anything: whatever the
call falls through to (another rule, the tier default, deny-by-default) still
applies. Limits therefore always go in `params`; `where` only narrows scope.

## 2026-07-09 — Stateful conditions deferred

Rate limits and cumulative per-session limits are part of the policy design
but need shared state between evaluations; they land together with the audit
log rather than being bolted onto the stateless engine. Time windows are
stateless and are already in.
