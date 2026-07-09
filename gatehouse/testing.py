"""Policy test harness: policies without tests are policies waiting to be bypassed.

Policies gate real actions, so they get tests like code does. A scenario
file (``*.test.yaml``) names the policy — and optionally the registry — it
exercises, then declares proposed actions and the disposition each must
produce:

.. code-block:: yaml

    policy: travel.yaml
    scenarios:
      - name: booking over the price cap is denied
        agent: trip-planner
        tool: book_flight
        params: {price: 812}
        expect: deny
        reason_contains: exceeds the maximum

Scenarios in one file run in order and share usage state, so limit
behaviour is testable: two bookings then "the third is denied". The harness
is a pure consumer of the decision logic — it keeps its usage state in
memory for the run and writes no audit records.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.gate import decide
from gatehouse.policy import PolicyEngine
from gatehouse.registry import Registry
from gatehouse.usage import UsageTracker

SCENARIO_GLOB = "*.test.yaml"


class Scenario(BaseModel):
    """One declared expectation: this proposed action produces this disposition."""

    model_config = ConfigDict(extra="forbid")

    name: str
    agent: str
    tool: str
    params: dict[str, Any] = Field(default_factory=dict)
    session: str | None = None
    at: datetime | None = Field(
        default=None, description="Pin the evaluation clock (for time windows and limits)."
    )
    expect: Disposition
    reason_contains: str | None = Field(
        default=None, description="Substring the evaluation's reason must include."
    )

    @field_validator("at")
    @classmethod
    def _naive_times_are_utc(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class ScenarioFile(BaseModel):
    """A parsed scenario file: which policy it exercises, and the expectations."""

    model_config = ConfigDict(extra="forbid")

    policy: str
    registry: str | None = None
    scenarios: list[Scenario] = Field(min_length=1)


@dataclass(frozen=True)
class ScenarioResult:
    """The outcome of one scenario: what was expected, what actually happened."""

    scenario: Scenario
    evaluation: Evaluation
    failure: str | None

    @property
    def passed(self) -> bool:
        return self.failure is None


def run_file(path: str | Path) -> list[ScenarioResult]:
    """Run every scenario in one file, in order, sharing usage state.

    Paths inside the file (``policy:``, ``registry:``) resolve relative to
    the file itself, so a scenario file can live next to what it tests.
    """
    path = Path(path)
    spec = ScenarioFile.model_validate(yaml.safe_load(path.read_bytes()))
    engine = PolicyEngine.from_file(_resolve(path, spec.policy))
    registry = Registry.from_file(_resolve(path, spec.registry)) if spec.registry else None

    usage = UsageTracker()
    results: list[ScenarioResult] = []
    for scenario in spec.scenarios:
        evaluation = decide(
            registry,
            engine,
            scenario.agent,
            scenario.tool,
            scenario.params,
            session_id=scenario.session,
            usage=usage,
            now=scenario.at,
        )
        usage.record_evaluation(evaluation)
        results.append(ScenarioResult(scenario, evaluation, _failure(scenario, evaluation)))
    return results


def discover(paths: list[Path]) -> list[Path]:
    """Scenario files under the given paths.

    Directories are searched recursively for ``*.test.yaml``; a path given
    directly is taken as a scenario file regardless of its name.
    """
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(sorted(path.rglob(SCENARIO_GLOB)))
        else:
            files.append(path)
    return files


def _resolve(scenario_path: Path, referenced: str) -> Path:
    candidate = Path(referenced)
    return candidate if candidate.is_absolute() else scenario_path.parent / candidate


def _failure(scenario: Scenario, evaluation: Evaluation) -> str | None:
    if evaluation.disposition is not scenario.expect:
        return (
            f"expected '{scenario.expect.value}', got '{evaluation.disposition.value}' "
            f"— {evaluation.reason}"
        )
    if scenario.reason_contains is not None and scenario.reason_contains not in evaluation.reason:
        return f"reason does not contain {scenario.reason_contains!r}: {evaluation.reason}"
    return None
