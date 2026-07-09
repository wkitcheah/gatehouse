# Contributing

Thanks for looking under the hood. Gatehouse is small on purpose; keeping
it understandable is a feature.

## Setup

```bash
python3.11 -m venv .venv && source .venv/bin/activate   # 3.11 or 3.12
pip install -e ".[dev]"
```

The dashboard frontend only needs Node if you change it: source in `ui/`,
built assets committed under `gatehouse/ui/` (`cd ui && npm install &&
npm run build`). Commit the rebuilt assets with the source change.

## Before every commit

```bash
pytest
ruff check . && ruff format --check .
mypy gatehouse tests
```

All three must pass — CI runs exactly these on Python 3.11 and 3.12.

## What we hold the line on

- **Deny by default; explicit allow; every disposition explainable.** Any
  change to evaluation semantics must keep reasons exact and defensible.
- **The policy engine stays stateless** and the audit log append-only.
  State lives in the gate; advisory paths (`check`, the test harness)
  record nothing.
- **Runtime dependencies stay minimal** (pydantic, PyYAML, click). Anything
  heavier belongs in an extra (`ui`, `mcp`). Open an issue before adding a
  dependency.
- **Core makes no network calls.** Integrations live in `gatehouse/adapters/`.
- **Every rule type and tier gets positive and negative tests.** New policy
  semantics need engine tests *and* an end-to-end exercise; a behaviour
  that only a unit test has seen is not done.
- **Examples run as written.** If a doc shows a command and its output,
  both must be real.

## Decisions

Changes that affect policy semantics (precedence, defaults, tier
interactions, what counts toward a limit) get an entry in
[`docs/decisions.md`](docs/decisions.md): what was decided and why. If
you're unsure whether your change qualifies, it does.

One boundary worth knowing: tamper-evident audit mechanisms (hash chains,
cross-signing, cryptographic binding of records to execution) are out of
scope for this project. The audit log is ordinary structured JSONL by
design; please don't send PRs adding cryptographic evidence schemes.

## Commits

Conventional commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`,
`chore:`, `ci:`), small and self-contained, each one green.
