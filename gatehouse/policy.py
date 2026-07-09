"""Declarative policy engine.

Policies are plain YAML documents: a set of rules, each naming the agents and
tools it covers, the disposition it grants, and optional parameter constraints
and time windows. The engine evaluates one proposed action at a time and
returns an :class:`~gatehouse.dispositions.Evaluation` that can always explain
itself.

Three principles govern the semantics (recorded in ``docs/decisions.md``):

1. **Deny by default.** An action no rule covers is denied.
2. **Most restrictive wins.** When several rules match, the most restrictive
   candidate disposition is binding.
3. **Tiers are ceilings, not suggestions.** An agent's autonomy tier caps what
   any rule can grant it; a rule can tighten the tier's posture but never
   loosen it.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, time, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from gatehouse.dispositions import Disposition, Evaluation, most_restrictive

WILDCARD = "*"


class AutonomyTier(StrEnum):
    """How much independent authority an agent holds.

    The tier decides two things: the *default* disposition when no rule
    matches an action, and the *ceiling* on what any rule may grant. Whether
    an action is "mutating" comes from the policy's tool declarations; an
    undeclared tool is treated as mutating, because guessing the safe way
    round is the only acceptable guess.
    """

    READ_ONLY = "read_only"
    """Non-mutating tools are allowed; everything else is denied."""

    SUPERVISED = "supervised"
    """Mutating actions require human approval, even if a rule allows them."""

    GOVERNED = "governed"
    """Rules apply as written; actions outside the rules are denied."""

    HUMAN_ONLY = "human_only"
    """Every action requires human approval."""


class ParamConstraint(BaseModel):
    """Constraints on a single parameter of a tool call.

    A constrained parameter must be present in the call: a constraint that
    cannot be checked is treated as breached, not waved through.
    """

    model_config = ConfigDict(extra="forbid")

    min: float | None = None
    max: float | None = None
    allowed: list[str | int | float] | None = Field(
        default=None, description="Exhaustive allowlist of permitted values."
    )
    pattern: str | None = Field(
        default=None, description="Regular expression the full string value must match."
    )

    @field_validator("pattern")
    @classmethod
    def _pattern_must_compile(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                re.compile(value)
            except re.error as exc:
                raise ValueError(f"invalid regular expression '{value}': {exc}") from exc
        return value

    def check(self, name: str, params: dict[str, Any]) -> str | None:
        """Check ``params[name]`` and return a breach description, or None."""
        if name not in params:
            return f"parameter '{name}' is constrained but missing from the call"
        value = params[name]
        if self.min is not None or self.max is not None:
            if isinstance(value, bool) or not isinstance(value, int | float):
                return (
                    f"parameter '{name}' must be numeric to check bounds, "
                    f"got {type(value).__name__}"
                )
            if self.min is not None and value < self.min:
                return f"parameter '{name}' = {value} is below the minimum {self.min}"
            if self.max is not None and value > self.max:
                return f"parameter '{name}' = {value} exceeds the maximum {self.max}"
        if self.allowed is not None and value not in self.allowed:
            return f"parameter '{name}' = {value!r} is not in the allowed list"
        if self.pattern is not None:
            if not isinstance(value, str):
                return (
                    f"parameter '{name}' must be a string to match a pattern, "
                    f"got {type(value).__name__}"
                )
            if re.fullmatch(self.pattern, value) is None:
                return f"parameter '{name}' = {value!r} does not match pattern '{self.pattern}'"
        return None


_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class TimeWindow(BaseModel):
    """A recurring window during which a rule applies.

    The day-of-week check uses the local date of the moment being tested. A
    window whose ``end`` is earlier than its ``start`` (e.g. 22:00-06:00)
    wraps past midnight.
    """

    model_config = ConfigDict(extra="forbid")

    days: list[str] | None = Field(
        default=None, description="Weekday names ('mon'..'sun'); omit for every day."
    )
    start: time = time(0, 0)
    end: time = time(23, 59, 59)
    timezone: str = "UTC"

    @field_validator("days")
    @classmethod
    def _days_must_be_known(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized = [day.lower() for day in value]
        unknown = [day for day in normalized if day not in _DAY_NAMES]
        if unknown:
            raise ValueError(f"unknown day names {unknown}; use {list(_DAY_NAMES)}")
        return normalized

    @field_validator("timezone")
    @classmethod
    def _timezone_must_exist(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"unknown timezone '{value}'") from exc
        return value

    def contains(self, moment: datetime) -> bool:
        """Whether ``moment`` (an aware datetime) falls inside this window."""
        local = moment.astimezone(ZoneInfo(self.timezone))
        if self.days is not None and _DAY_NAMES[local.weekday()] not in self.days:
            return False
        now = local.time()
        if self.start <= self.end:
            return self.start <= now <= self.end
        return now >= self.start or now <= self.end


class LimitScope(StrEnum):
    """How far back a limit looks when counting prior usage.

    Clock scopes are rolling windows measured back from the moment of
    evaluation, not calendar buckets — "the last hour", not "since the top
    of the hour" — so a burst can never slip through a bucket boundary.
    ``session`` scopes to the caller-supplied session id and never expires.
    """

    MINUTE = "minute"
    HOUR = "hour"
    DAY = "day"
    SESSION = "session"

    @property
    def window(self) -> timedelta | None:
        """The rolling look-back window; None means session-scoped."""
        return _SCOPE_WINDOWS[self]

    def describe(self) -> str:
        return "in this session" if self is LimitScope.SESSION else f"in the last {self.value}"


_SCOPE_WINDOWS: dict[LimitScope, timedelta | None] = {
    LimitScope.MINUTE: timedelta(minutes=1),
    LimitScope.HOUR: timedelta(hours=1),
    LimitScope.DAY: timedelta(days=1),
    LimitScope.SESSION: None,
}


class Limit(BaseModel):
    """A bound on aggregate behaviour, where per-action rules are blind.

    Exactly one kind per limit: ``max_calls`` caps how often the rule's
    action may happen within the scope (the runaway loop); ``cumulative``
    names a numeric parameter whose sum within the scope may not exceed
    ``max`` (the salami slicer — fifty bookings each under the per-action
    price cap). Only actions that could proceed consume a limit; denied
    attempts cost nothing.
    """

    model_config = ConfigDict(extra="forbid")

    max_calls: int | None = Field(default=None, gt=0)
    cumulative: str | None = Field(
        default=None, description="Parameter whose values are summed within the scope."
    )
    max: float | None = Field(
        default=None, description="Ceiling on the cumulative sum; requires 'cumulative'."
    )
    per: LimitScope

    @model_validator(mode="after")
    def _exactly_one_kind(self) -> Limit:
        if (self.max_calls is None) == (self.cumulative is None):
            raise ValueError("a limit is either 'max_calls' or 'cumulative', exactly one")
        if self.cumulative is not None and self.max is None:
            raise ValueError("a cumulative limit needs 'max'")
        if self.max_calls is not None and self.max is not None:
            raise ValueError("'max' belongs to cumulative limits; rate limits use 'max_calls'")
        return self


class UsageView(Protocol):
    """Read-only view of prior usage, supplied by whoever keeps state.

    The engine stays stateless: instead of remembering the past it asks
    this view about it, and answers as a pure function of policy, call,
    clock, and view. The gate passes its usage tracker; standalone
    evaluation defaults to zero usage, so limits only bind where someone
    actually keeps state.
    """

    def calls(
        self,
        agent_id: str,
        rule_id: str,
        scope: LimitScope,
        session_id: str | None,
        now: datetime,
    ) -> int:
        """How many prior calls matched this rule within the scope."""
        ...

    def total(
        self,
        param: str,
        agent_id: str,
        rule_id: str,
        scope: LimitScope,
        session_id: str | None,
        now: datetime,
    ) -> float:
        """The sum of ``param`` over prior calls matching this rule within the scope."""
        ...


class _ZeroUsage:
    """The empty past: used when no usage state is supplied."""

    def calls(
        self,
        agent_id: str,
        rule_id: str,
        scope: LimitScope,
        session_id: str | None,
        now: datetime,
    ) -> int:
        return 0

    def total(
        self,
        param: str,
        agent_id: str,
        rule_id: str,
        scope: LimitScope,
        session_id: str | None,
        now: datetime,
    ) -> float:
        return 0.0


_ZERO_USAGE = _ZeroUsage()


class Rule(BaseModel):
    """One declarative rule: who may do what, under which constraints.

    ``agents`` and ``tools`` accept exact names or ``"*"``. Parameter clauses
    play two distinct roles:

    - ``where`` *selects*: the rule applies only to calls whose parameters
      satisfy every predicate. A call that doesn't (or omits the parameter)
      simply isn't covered by this rule — no breach, no disposition.
    - ``params`` *enforces*: once the rule applies, every constraint must
      hold. A breach — including a missing or untypable parameter — replaces
      the rule's disposition with ``on_breach`` (deny unless the rule
      escalates instead).

    Never use ``where`` to enforce a limit: an agent escapes a ``where``
    clause by omitting the parameter, which is exactly why enforcement
    belongs in ``params``.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    description: str | None = None
    agents: list[str] = Field(default_factory=lambda: [WILDCARD])
    tools: list[str] = Field(default_factory=lambda: [WILDCARD])
    disposition: Disposition
    where: dict[str, ParamConstraint] = Field(default_factory=dict)
    params: dict[str, ParamConstraint] = Field(default_factory=dict)
    limits: list[Limit] = Field(default_factory=list)
    when: TimeWindow | None = None
    on_breach: Disposition = Disposition.DENY
    reason: str | None = Field(
        default=None, description="Custom reason string reported when the rule decides."
    )

    def matches(self, agent_id: str, tool: str, params: dict[str, Any], now: datetime) -> bool:
        """Whether this rule covers the given call at ``now``."""
        if WILDCARD not in self.agents and agent_id not in self.agents:
            return False
        if WILDCARD not in self.tools and tool not in self.tools:
            return False
        if self.when is not None and not self.when.contains(now):
            return False
        return all(
            constraint.check(name, params) is None for name, constraint in self.where.items()
        )


class ToolSpec(BaseModel):
    """Policy-level metadata about a tool."""

    model_config = ConfigDict(extra="forbid")

    mutating: bool = Field(
        default=True,
        description="Whether the tool changes external state. Defaults to the safe answer.",
    )
    description: str | None = None


class Policy(BaseModel):
    """A parsed policy document: tool declarations plus an ordered rule list."""

    model_config = ConfigDict(extra="forbid")

    version: str
    name: str | None = None
    tools: dict[str, ToolSpec] = Field(default_factory=dict)
    rules: list[Rule] = Field(default_factory=list)

    @field_validator("version", mode="before")
    @classmethod
    def _version_as_string(cls, value: Any) -> Any:
        # YAML reads `version: 1` as an int; policy versions are opaque labels.
        return str(value) if isinstance(value, int | float) else value

    @model_validator(mode="after")
    def _rule_ids_must_be_unique(self) -> Policy:
        seen: set[str] = set()
        for rule in self.rules:
            if rule.id in seen:
                raise ValueError(f"duplicate rule id '{rule.id}'")
            seen.add(rule.id)
        return self


def _tier_default(tier: AutonomyTier, tool: str, mutating: bool) -> tuple[Disposition, str]:
    """The disposition an agent's tier grants when no rule covers the action."""
    kind = "mutating" if mutating else "non-mutating"
    if tier is AutonomyTier.READ_ONLY:
        if mutating:
            return Disposition.DENY, f"tier 'read_only' denies {kind} tool '{tool}'"
        return Disposition.ALLOW, f"tier 'read_only' allows {kind} tool '{tool}'"
    if tier is AutonomyTier.SUPERVISED:
        if mutating:
            return (
                Disposition.REQUIRE_APPROVAL,
                f"tier 'supervised' requires approval for {kind} tool '{tool}'",
            )
        return Disposition.ALLOW, f"tier 'supervised' allows {kind} tool '{tool}'"
    if tier is AutonomyTier.GOVERNED:
        return (
            Disposition.DENY,
            f"tier 'governed' denies tool '{tool}': no rule grants it (deny by default)",
        )
    return Disposition.REQUIRE_APPROVAL, f"tier 'human_only' requires approval for tool '{tool}'"


def _tier_ceiling(tier: AutonomyTier, mutating: bool) -> Disposition | None:
    """The floor of restrictiveness the tier imposes on any rule outcome."""
    if tier is AutonomyTier.READ_ONLY and mutating:
        return Disposition.DENY
    if tier is AutonomyTier.SUPERVISED and mutating:
        return Disposition.REQUIRE_APPROVAL
    if tier is AutonomyTier.HUMAN_ONLY:
        return Disposition.REQUIRE_APPROVAL
    return None


class PolicyEngine:
    """Evaluates proposed actions against a loaded policy.

    The engine is deterministic and side-effect free: given the same policy,
    action, and clock, it returns the same evaluation. Persistence (audit) and
    enforcement (holding an action for approval) belong to other components.
    """

    def __init__(self, policy: Policy, *, digest: str | None = None) -> None:
        self.policy = policy
        self.digest = digest

    @classmethod
    def from_file(cls, path: str | Path) -> PolicyEngine:
        """Load a policy YAML file, recording its SHA-256 digest.

        The digest pins every evaluation to the exact policy text in force,
        so an audit entry can be traced to the policy that produced it.
        """
        raw = Path(path).read_bytes()
        data = yaml.safe_load(raw)
        policy = Policy.model_validate(data)
        return cls(policy, digest=hashlib.sha256(raw).hexdigest())

    def evaluate(
        self,
        agent_id: str,
        tool: str,
        params: dict[str, Any] | None = None,
        *,
        tier: AutonomyTier | None = None,
        session_id: str | None = None,
        usage: UsageView | None = None,
        now: datetime | None = None,
    ) -> Evaluation:
        """Evaluate one proposed action and return the binding disposition.

        ``tier`` is the acting agent's autonomy tier, when known; the agent
        registry supplies it in normal operation. ``session_id`` scopes
        session limits and ``usage`` answers questions about prior activity;
        the gate supplies both. ``now`` exists so tests and replays can pin
        the clock.
        """
        params = params or {}
        now = now or datetime.now(UTC)
        usage = usage if usage is not None else _ZERO_USAGE
        mutating = self.policy.tools.get(tool, ToolSpec()).mutating

        matched = [rule for rule in self.policy.rules if rule.matches(agent_id, tool, params, now)]
        candidates: list[tuple[Disposition, str]] = []
        for rule in matched:
            breach = self._first_breach(rule, agent_id, params, session_id, usage, now)
            if breach is not None:
                candidates.append((rule.on_breach, f"rule '{rule.id}': {breach}"))
            else:
                candidates.append((rule.disposition, rule.reason or f"rule '{rule.id}' matched"))

        if candidates:
            disposition = most_restrictive(d for d, _ in candidates)
            reason = next(r for d, r in candidates if d is disposition)
        elif tier is not None:
            disposition, reason = _tier_default(tier, tool, mutating)
        else:
            disposition = Disposition.DENY
            reason = f"no rule matches agent '{agent_id}' on tool '{tool}' (deny by default)"

        if tier is not None:
            ceiling = _tier_ceiling(tier, mutating)
            if ceiling is not None and ceiling.severity > disposition.severity:
                kind = "mutating" if mutating else "non-mutating"
                reason = (
                    f"tier '{tier.value}' caps {kind} tool '{tool}' at "
                    f"'{ceiling.value}' (rule outcome was '{disposition.value}': {reason})"
                )
                disposition = ceiling

        return Evaluation(
            disposition=disposition,
            reason=reason,
            agent_id=agent_id,
            tool=tool,
            matched_rules=[rule.id for rule in matched],
            tier=tier.value if tier is not None else None,
            session_id=session_id,
            limit_contributions=self._limit_contributions(matched, params),
            policy_version=self.policy.version,
            policy_digest=self.digest,
            evaluated_at=now,
        )

    def _first_breach(
        self,
        rule: Rule,
        agent_id: str,
        params: dict[str, Any],
        session_id: str | None,
        usage: UsageView,
        now: datetime,
    ) -> str | None:
        """The first breached constraint or limit on a matched rule, if any."""
        for name, constraint in rule.params.items():
            breach = constraint.check(name, params)
            if breach is not None:
                return breach
        for limit in rule.limits:
            breach = self._check_limit(rule, limit, agent_id, params, session_id, usage, now)
            if breach is not None:
                return breach
        return None

    def _check_limit(
        self,
        rule: Rule,
        limit: Limit,
        agent_id: str,
        params: dict[str, Any],
        session_id: str | None,
        usage: UsageView,
        now: datetime,
    ) -> str | None:
        """Whether this call would take the rule's usage past the limit."""
        if limit.max_calls is not None:
            prior = usage.calls(agent_id, rule.id, limit.per, session_id, now)
            if prior + 1 > limit.max_calls:
                return (
                    f"rate limit exceeded: {prior} calls already made "
                    f"{limit.per.describe()} (max {limit.max_calls})"
                )
            return None
        if limit.cumulative is None or limit.max is None:  # pragma: no cover - validator holds
            return None
        param = limit.cumulative
        if param not in params:
            return f"parameter '{param}' is counted by a cumulative limit but missing from the call"
        value = params[param]
        if isinstance(value, bool) or not isinstance(value, int | float):
            return (
                f"parameter '{param}' must be numeric for a cumulative limit, "
                f"got {type(value).__name__}"
            )
        prior_total = usage.total(param, agent_id, rule.id, limit.per, session_id, now)
        if prior_total + value > limit.max:
            return (
                f"cumulative limit exceeded: {param} already totals {prior_total} "
                f"{limit.per.describe()}; adding {value} exceeds the maximum {limit.max}"
            )
        return None

    @staticmethod
    def _limit_contributions(matched: list[Rule], params: dict[str, Any]) -> dict[str, float]:
        """Numeric values of parameters that cumulative limits count.

        Recorded on the evaluation (and audited) so usage can be rebuilt
        after a restart. Only parameters policy actually examined appear.
        """
        contributions: dict[str, float] = {}
        for rule in matched:
            for limit in rule.limits:
                if limit.cumulative is None:
                    continue
                value = params.get(limit.cumulative)
                if isinstance(value, bool) or not isinstance(value, int | float):
                    continue
                contributions[limit.cumulative] = float(value)
        return contributions
