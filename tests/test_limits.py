"""Tests for rate and cumulative limits: scopes, sessions, and rebuilt state."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from gatehouse.audit import AuditLog
from gatehouse.dispositions import Disposition
from gatehouse.gate import Gate
from gatehouse.policy import (
    AutonomyTier,
    Limit,
    LimitScope,
    ParamConstraint,
    Policy,
    PolicyEngine,
    Rule,
)
from gatehouse.registry import AgentSpec, Registry

T0 = datetime(2026, 7, 6, 12, 0, tzinfo=UTC)


def build_gate(rules: list[Rule], tmp_path: Path) -> Gate:
    registry = Registry(
        agents=[
            AgentSpec(
                id="trip-planner",
                owner="ops@example.test",
                tier=AutonomyTier.GOVERNED,
                allowed_tools=["*"],
            )
        ]
    )
    engine = PolicyEngine(Policy(version="1", rules=rules))
    return Gate(registry, engine, AuditLog(tmp_path / "audit.jsonl"))


def booking_rule(**overrides: object) -> Rule:
    fields: dict[str, object] = {
        "id": "book-flights",
        "tools": ["book_flight"],
        "disposition": Disposition.ALLOW,
    }
    fields.update(overrides)
    return Rule.model_validate(fields)


class TestLimitModel:
    def test_rate_limit_parses(self) -> None:
        limit = Limit(max_calls=5, per=LimitScope.MINUTE)
        assert limit.max_calls == 5

    def test_cumulative_limit_parses(self) -> None:
        limit = Limit(cumulative="price", max=2000, per=LimitScope.SESSION)
        assert limit.cumulative == "price"

    def test_must_be_exactly_one_kind(self) -> None:
        with pytest.raises(ValidationError, match="exactly one"):
            Limit(per=LimitScope.MINUTE)
        with pytest.raises(ValidationError, match="exactly one"):
            Limit(max_calls=5, cumulative="price", max=100, per=LimitScope.MINUTE)

    def test_cumulative_requires_max(self) -> None:
        with pytest.raises(ValidationError, match="needs 'max'"):
            Limit(cumulative="price", per=LimitScope.SESSION)

    def test_rate_limit_rejects_max(self) -> None:
        with pytest.raises(ValidationError, match="belongs to cumulative"):
            Limit(max_calls=5, max=100, per=LimitScope.MINUTE)


class TestRateLimits:
    def rate_limited_gate(self, tmp_path: Path) -> Gate:
        rule = booking_rule(limits=[Limit(max_calls=2, per=LimitScope.MINUTE)])
        return build_gate([rule], tmp_path)

    def test_calls_within_the_limit_proceed(self, tmp_path: Path) -> None:
        gate = self.rate_limited_gate(tmp_path)
        first = gate.evaluate("trip-planner", "book_flight", {}, now=T0)
        second = gate.evaluate("trip-planner", "book_flight", {}, now=T0 + timedelta(seconds=1))
        assert first.disposition is Disposition.ALLOW
        assert second.disposition is Disposition.ALLOW

    def test_the_call_over_the_limit_is_denied_with_reason(self, tmp_path: Path) -> None:
        gate = self.rate_limited_gate(tmp_path)
        for seconds in (0, 1):
            gate.evaluate("trip-planner", "book_flight", {}, now=T0 + timedelta(seconds=seconds))
        third = gate.evaluate("trip-planner", "book_flight", {}, now=T0 + timedelta(seconds=2))
        assert third.disposition is Disposition.DENY
        assert "rate limit exceeded" in third.reason
        assert "2 calls already made in the last minute" in third.reason

    def test_the_window_rolls(self, tmp_path: Path) -> None:
        gate = self.rate_limited_gate(tmp_path)
        for seconds in (0, 1):
            gate.evaluate("trip-planner", "book_flight", {}, now=T0 + timedelta(seconds=seconds))
        later = gate.evaluate("trip-planner", "book_flight", {}, now=T0 + timedelta(seconds=90))
        assert later.disposition is Disposition.ALLOW

    def test_clock_scopes_count_across_sessions(self, tmp_path: Path) -> None:
        gate = self.rate_limited_gate(tmp_path)
        gate.evaluate("trip-planner", "book_flight", {}, session_id="a", now=T0)
        gate.evaluate("trip-planner", "book_flight", {}, session_id="b", now=T0)
        third = gate.evaluate(
            "trip-planner", "book_flight", {}, session_id="c", now=T0 + timedelta(seconds=1)
        )
        assert third.disposition is Disposition.DENY

    def test_denied_attempts_consume_nothing(self, tmp_path: Path) -> None:
        rule = booking_rule(
            params={"price": ParamConstraint(max=500)},
            limits=[Limit(max_calls=2, per=LimitScope.MINUTE)],
        )
        gate = build_gate([rule], tmp_path)
        denied = gate.evaluate("trip-planner", "book_flight", {"price": 900}, now=T0)
        assert denied.disposition is Disposition.DENY
        for seconds in (1, 2):
            allowed = gate.evaluate(
                "trip-planner", "book_flight", {"price": 100}, now=T0 + timedelta(seconds=seconds)
            )
            assert allowed.disposition is Disposition.ALLOW


class TestCumulativeLimits:
    def budgeted_gate(self, tmp_path: Path) -> Gate:
        rule = booking_rule(limits=[Limit(cumulative="price", max=1000, per=LimitScope.SESSION)])
        return build_gate([rule], tmp_path)

    def test_spend_within_budget_proceeds(self, tmp_path: Path) -> None:
        gate = self.budgeted_gate(tmp_path)
        for price in (450, 450):
            evaluation = gate.evaluate(
                "trip-planner", "book_flight", {"price": price}, session_id="s1", now=T0
            )
            assert evaluation.disposition is Disposition.ALLOW

    def test_the_call_that_would_exceed_budget_is_denied(self, tmp_path: Path) -> None:
        gate = self.budgeted_gate(tmp_path)
        for price in (450, 450):
            gate.evaluate("trip-planner", "book_flight", {"price": price}, session_id="s1", now=T0)
        third = gate.evaluate(
            "trip-planner", "book_flight", {"price": 450}, session_id="s1", now=T0
        )
        assert third.disposition is Disposition.DENY
        assert "cumulative limit exceeded" in third.reason
        assert "price already totals 900.0 in this session" in third.reason

    def test_a_fresh_session_has_a_fresh_budget(self, tmp_path: Path) -> None:
        gate = self.budgeted_gate(tmp_path)
        for price in (450, 450):
            gate.evaluate("trip-planner", "book_flight", {"price": price}, session_id="s1", now=T0)
        other = gate.evaluate(
            "trip-planner", "book_flight", {"price": 450}, session_id="s2", now=T0
        )
        assert other.disposition is Disposition.ALLOW

    def test_no_session_id_accumulates_forever(self, tmp_path: Path) -> None:
        gate = self.budgeted_gate(tmp_path)
        for price in (450, 450):
            gate.evaluate("trip-planner", "book_flight", {"price": price}, now=T0)
        much_later = gate.evaluate(
            "trip-planner", "book_flight", {"price": 450}, now=T0 + timedelta(days=30)
        )
        assert much_later.disposition is Disposition.DENY

    def test_missing_counted_parameter_is_a_breach(self, tmp_path: Path) -> None:
        gate = self.budgeted_gate(tmp_path)
        evaluation = gate.evaluate("trip-planner", "book_flight", {}, session_id="s1", now=T0)
        assert evaluation.disposition is Disposition.DENY
        assert "missing from the call" in evaluation.reason

    def test_non_numeric_counted_parameter_is_a_breach(self, tmp_path: Path) -> None:
        gate = self.budgeted_gate(tmp_path)
        evaluation = gate.evaluate(
            "trip-planner", "book_flight", {"price": "cheap"}, session_id="s1", now=T0
        )
        assert evaluation.disposition is Disposition.DENY
        assert "must be numeric" in evaluation.reason


class TestRestartSurvival:
    def test_budgets_survive_a_gate_restart(self, tmp_path: Path) -> None:
        rule = booking_rule(limits=[Limit(cumulative="price", max=1000, per=LimitScope.SESSION)])
        gate = build_gate([rule], tmp_path)
        for price in (450, 450):
            gate.evaluate("trip-planner", "book_flight", {"price": price}, session_id="s1", now=T0)

        restarted = build_gate([rule], tmp_path)
        evaluation = restarted.evaluate(
            "trip-planner", "book_flight", {"price": 450}, session_id="s1", now=T0
        )
        assert evaluation.disposition is Disposition.DENY
        assert "cumulative limit exceeded" in evaluation.reason


class TestAuditCarriesUsageContext:
    def test_session_and_contributions_are_recorded(self, tmp_path: Path) -> None:
        rule = booking_rule(limits=[Limit(cumulative="price", max=1000, per=LimitScope.SESSION)])
        gate = build_gate([rule], tmp_path)
        gate.evaluate(
            "trip-planner",
            "book_flight",
            {"price": 450, "destination": "SIN"},
            session_id="s1",
            now=T0,
        )
        (record,) = gate.audit_log.records()
        assert record.session_id == "s1"
        assert record.limit_contributions == {"price": 450.0}
        assert "destination" not in record.limit_contributions


class TestStandaloneEngine:
    def test_limits_pass_with_no_usage_state(self) -> None:
        rule = booking_rule(limits=[Limit(max_calls=1, per=LimitScope.MINUTE)])
        engine = PolicyEngine(Policy(version="1", rules=[rule]))
        for _ in range(3):
            evaluation = engine.evaluate("trip-planner", "book_flight", {})
            assert evaluation.disposition is Disposition.ALLOW


class TestLimitsFromYaml:
    def test_limits_parse_and_bind_from_a_policy_file(self, tmp_path: Path) -> None:
        policy_path = tmp_path / "policy.yaml"
        policy_path.write_text(
            """\
version: 1
rules:
  - id: book-flights
    tools: [book_flight]
    disposition: allow
    limits:
      - {max_calls: 1, per: minute}
      - {cumulative: price, max: 1000, per: session}
"""
        )
        registry = Registry(
            agents=[
                AgentSpec(
                    id="trip-planner",
                    owner="ops@example.test",
                    tier=AutonomyTier.GOVERNED,
                    allowed_tools=["*"],
                )
            ]
        )
        gate = Gate(
            registry, PolicyEngine.from_file(policy_path), AuditLog(tmp_path / "audit.jsonl")
        )
        first = gate.evaluate("trip-planner", "book_flight", {"price": 100}, now=T0)
        second = gate.evaluate(
            "trip-planner", "book_flight", {"price": 100}, now=T0 + timedelta(seconds=1)
        )
        assert first.disposition is Disposition.ALLOW
        assert second.disposition is Disposition.DENY
        assert "rate limit" in second.reason
