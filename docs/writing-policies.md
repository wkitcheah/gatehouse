# Writing policies

A guided walk from an empty file to a tested policy, using the fictional
travel-booking domain. Every command runs as written; outputs are shown
minus the policy digest, which depends on your exact file bytes. The
complete field reference is [policy-reference.md](policy-reference.md).

Setup, in an empty directory:

```bash
pip install -e .          # from a checkout (PyPI: gatehouse-ai, once published)
```

## 1. Start from nothing — and notice what nothing means

Create the smallest legal policy:

```yaml
# policy.yaml
version: 1
```

Ask the gate what an agent may do:

```bash
$ gatehouse check trip-planner search_flights -p policy.yaml
deny  trip-planner → search_flights
  reason: no rule matches agent 'trip-planner' on tool 'search_flights' (deny by default)
```

Nothing is allowed until something allows it. `check` is advisory — it
records nothing, consumes no budgets — and its exit code is scriptable:
`0` may proceed, `2` needs approval, `1` denied.

## 2. Register the agent

Policy answers "under what conditions"; the registry answers "who exists
at all". Create it:

```yaml
# agents.yaml
agents:
  - id: trip-planner
    owner: you@example.test
    tier: governed
    allowed_tools: [search_flights, book_flight, cancel_booking]
```

From now on, pass both files. Identity is checked first — an agent you
didn't register is denied before policy is even consulted:

```bash
$ gatehouse check rogue-agent search_flights -p policy.yaml -r agents.yaml
deny  rogue-agent → search_flights
  reason: agent 'rogue-agent' is not registered (unregistered agents are denied)
```

The `governed` tier means: rules are the whole grant. (Other tiers:
`read_only` and `supervised` allow non-mutating tools by default;
`human_only` escalates everything. See the reference.)

## 3. Declare your tools, then allow the harmless one

Tell the gate which tools mutate the world — an undeclared tool is assumed
mutating — and write the first rule:

```yaml
# policy.yaml
version: 1
name: travel

tools:
  search_flights: {mutating: false}
  book_flight: {mutating: true}
  cancel_booking: {mutating: true}

rules:
  - id: allow-search
    agents: [trip-planner]
    tools: [search_flights]
    disposition: allow
```

```bash
$ gatehouse check trip-planner search_flights -p policy.yaml -r agents.yaml
allow  trip-planner → search_flights
  reason: rule 'allow-search' matched
  matched rules: allow-search
```

## 4. Allow bookings — within a cap

An unconditional allow on `book_flight` would grant too much. Constrain
the parameters the rule enforces:

```yaml
  - id: book-within-budget
    agents: [trip-planner]
    tools: [book_flight]
    disposition: allow
    params:
      price: {max: 500}
```

```bash
$ gatehouse check trip-planner book_flight -p policy.yaml -r agents.yaml --param price=812
deny  trip-planner → book_flight
  reason: rule 'book-within-budget': parameter 'price' = 812 exceeds the maximum 500.0
```

Two details worth noticing. `--param` values parse as YAML, so `price=812`
arrives as a number. And try omitting the price entirely: still denied —
**a constraint that cannot be checked counts as breached**, otherwise an
agent could bypass the cap by not mentioning the price.

## 5. Flag, don't block: `where` selects

Suppose bookings to certain destinations should proceed but be marked for
review. That rule shouldn't *enforce* a destination — it should apply
*only to* those destinations. That is `where`:

```yaml
  - id: flag-watchlist-destinations
    agents: [trip-planner]
    tools: [book_flight]
    disposition: allow_with_flag
    where:
      destination: {allowed: [KTM, TIA]}
    reason: destination is on the review watchlist
```

```bash
$ gatehouse check trip-planner book_flight -p policy.yaml -r agents.yaml \
    --param price=348 --param destination=KTM
allow_with_flag  trip-planner → book_flight
  reason: destination is on the review watchlist
  matched rules: book-within-budget, flag-watchlist-destinations
```

Both rules matched; the more restrictive disposition won. That is the
general law: **when rules disagree, the most restrictive candidate is
binding** — rule order never matters. A booking to KTM at 812 is still
denied: the budget rule's breach outranks the flag.

## 6. Bound the aggregate: limits

Every booking above passes the $500 cap one at a time; fifty of them is
still a $22,500 incident. Add a session budget to the booking rule:

```yaml
  - id: book-within-budget
    agents: [trip-planner]
    tools: [book_flight]
    disposition: allow
    params:
      price: {max: 500}
    limits:
      - {cumulative: price, max: 2000, per: session}
```

Limits need memory, so a one-shot `check` (with no history) will pass —
but the gate enforces them across calls, scoped to the caller's session
id (the MCP proxy mints one per connection). `per: minute|hour|day` gives
rolling rate windows with no session needed. You will *test* the
cumulative behaviour in a moment, because the test harness replays
sequences.

## 7. Put a human in the loop

Cancellations are irreversible for the customer, so they are not for the
agent to decide alone:

```yaml
  - id: cancellations-need-a-human
    agents: [trip-planner]
    tools: [cancel_booking]
    disposition: require_approval
    reason: cancellations are irreversible and need a human decision
```

```bash
$ gatehouse check trip-planner cancel_booking -p policy.yaml -r agents.yaml --param booking_id=BK-1
require_approval  trip-planner → cancel_booking
  reason: cancellations are irreversible and need a human decision
```

At the real gate this writes a request to the approval queue and the
agent's call blocks until `gatehouse approve <id>` (or the dashboard)
resolves it. Unresolved requests expire, and expiry is a no.

## 8. Test the policy

Policies gate real actions; give them tests. Scenario files run in order
and share usage state, which makes the aggregate case testable:

```yaml
# travel.test.yaml
policy: policy.yaml
registry: agents.yaml

scenarios:
  - name: search is allowed
    agent: trip-planner
    tool: search_flights
    expect: allow

  - name: over-cap booking is denied
    agent: trip-planner
    tool: book_flight
    params: {price: 812}
    expect: deny
    reason_contains: exceeds the maximum

  - name: watchlist booking is flagged
    agent: trip-planner
    tool: book_flight
    params: {price: 348, destination: KTM}
    session: j1
    expect: allow_with_flag

  - name: cancellation needs a human
    agent: trip-planner
    tool: cancel_booking
    params: {booking_id: BK-1}
    expect: require_approval

  - name: four bookings fit the session budget
    agent: trip-planner
    tool: book_flight
    params: {price: 490}
    session: j2
    expect: allow
  # ...repeat the 490 booking three more times in session j2...
  - name: the fifth booking crosses 2000 and is denied
    agent: trip-planner
    tool: book_flight
    params: {price: 490}
    session: j2
    expect: deny
    reason_contains: cumulative limit exceeded
```

```bash
$ gatehouse test .
travel.test.yaml
  ✓ search is allowed
  ✓ over-cap booking is denied
  ...
```

Non-zero exit on any failure, so this belongs in CI next to your unit
tests. The dashboard's Policies view shows the same results — and shows
*nothing*, pointedly, for policies without tests.

## 9. Put it in front of a real agent

The finished policy is the one the travel demo runs. Gate any MCP server
without changing the agent or the server:

```bash
gatehouse run --agent trip-planner -p policy.yaml -r agents.yaml -- <your MCP server command>
```

…or gate plain Python functions with the decorator:

```python
from gatehouse.adapters import gated

@gated(gate, agent="trip-planner")
def book_flight(price: float, destination: str) -> str: ...
```

Watch everything live with `gatehouse ui -p policy.yaml -r agents.yaml
--tests .` — and see
[examples/travel-agent](../examples/travel-agent/README.md) for the full
working version of everything built here.
