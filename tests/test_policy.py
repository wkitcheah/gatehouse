"""Tests for the policy engine: matching, constraints, precedence, and tiers."""

from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

import pytest
from pydantic import ValidationError

from gatehouse.dispositions import Disposition
from gatehouse.policy import (
    AutonomyTier,
    ParamConstraint,
    Policy,
    PolicyEngine,
    Rule,
    TimeWindow,
    ToolSpec,
)


def make_engine(
    rules: list[Rule] | None = None,
    tools: dict[str, ToolSpec] | None = None,
) -> PolicyEngine:
    policy = Policy(version="1", rules=rules or [], tools=tools or {})
    return PolicyEngine(policy)


def allow_rule(rule_id: str = "allow-anything", **overrides: object) -> Rule:
    fields: dict[str, object] = {"id": rule_id, "disposition": Disposition.ALLOW}
    fields.update(overrides)
    return Rule.model_validate(fields)


class TestDenyByDefault:
    def test_empty_policy_denies(self) -> None:
        evaluation = make_engine().evaluate("trip-planner", "search_flights")
        assert evaluation.disposition is Disposition.DENY
        assert "deny by default" in evaluation.reason

    def test_non_matching_agent_denies(self) -> None:
        engine = make_engine([allow_rule(agents=["other-agent"])])
        evaluation = engine.evaluate("trip-planner", "search_flights")
        assert evaluation.disposition is Disposition.DENY
        assert evaluation.matched_rules == []

    def test_non_matching_tool_denies(self) -> None:
        engine = make_engine([allow_rule(tools=["book_hotel"])])
        assert engine.evaluate("trip-planner", "search_flights").disposition is Disposition.DENY


class TestRuleMatching:
    def test_exact_agent_and_tool_match_allows(self) -> None:
        engine = make_engine(
            [allow_rule("allow-search", agents=["trip-planner"], tools=["search_flights"])]
        )
        evaluation = engine.evaluate("trip-planner", "search_flights")
        assert evaluation.disposition is Disposition.ALLOW
        assert evaluation.matched_rules == ["allow-search"]

    def test_wildcards_match_any_agent_and_tool(self) -> None:
        engine = make_engine([allow_rule()])
        assert engine.evaluate("anyone", "anything").disposition is Disposition.ALLOW

    def test_custom_reason_is_reported(self) -> None:
        engine = make_engine([allow_rule(reason="searches are harmless")])
        assert engine.evaluate("a", "t").reason == "searches are harmless"


class TestParamConstraints:
    def test_max_breach_denies_with_reason(self) -> None:
        engine = make_engine([allow_rule("cap-price", params={"price": ParamConstraint(max=500)})])
        evaluation = engine.evaluate("a", "book_flight", {"price": 812})
        assert evaluation.disposition is Disposition.DENY
        assert "exceeds the maximum 500" in evaluation.reason
        assert "cap-price" in evaluation.reason

    def test_min_breach_denies(self) -> None:
        engine = make_engine([allow_rule(params={"nights": ParamConstraint(min=1)})])
        assert engine.evaluate("a", "t", {"nights": 0}).disposition is Disposition.DENY

    def test_value_within_bounds_allows(self) -> None:
        engine = make_engine([allow_rule(params={"price": ParamConstraint(min=0, max=500)})])
        assert engine.evaluate("a", "t", {"price": 499.5}).disposition is Disposition.ALLOW

    def test_allowlist_accepts_listed_value(self) -> None:
        constraint = ParamConstraint(allowed=["economy", "premium_economy"])
        engine = make_engine([allow_rule(params={"cabin": constraint})])
        assert engine.evaluate("a", "t", {"cabin": "economy"}).disposition is Disposition.ALLOW

    def test_allowlist_rejects_unlisted_value(self) -> None:
        constraint = ParamConstraint(allowed=["economy"])
        engine = make_engine([allow_rule(params={"cabin": constraint})])
        evaluation = engine.evaluate("a", "t", {"cabin": "first"})
        assert evaluation.disposition is Disposition.DENY
        assert "not in the allowed list" in evaluation.reason

    def test_pattern_full_match_required(self) -> None:
        constraint = ParamConstraint(pattern=r"[A-Z]{3}")
        engine = make_engine([allow_rule(params={"airport": constraint})])
        assert engine.evaluate("a", "t", {"airport": "SIN"}).disposition is Disposition.ALLOW
        assert engine.evaluate("a", "t", {"airport": "SINX"}).disposition is Disposition.DENY

    def test_missing_constrained_param_is_a_breach(self) -> None:
        engine = make_engine([allow_rule(params={"price": ParamConstraint(max=500)})])
        evaluation = engine.evaluate("a", "t", {})
        assert evaluation.disposition is Disposition.DENY
        assert "missing" in evaluation.reason

    def test_non_numeric_value_breaches_numeric_bounds(self) -> None:
        engine = make_engine([allow_rule(params={"price": ParamConstraint(max=500)})])
        assert engine.evaluate("a", "t", {"price": "cheap"}).disposition is Disposition.DENY

    def test_bool_does_not_satisfy_numeric_bounds(self) -> None:
        engine = make_engine([allow_rule(params={"price": ParamConstraint(max=500)})])
        assert engine.evaluate("a", "t", {"price": True}).disposition is Disposition.DENY

    def test_non_string_value_breaches_pattern(self) -> None:
        engine = make_engine([allow_rule(params={"code": ParamConstraint(pattern=r"\d+")})])
        assert engine.evaluate("a", "t", {"code": 123}).disposition is Disposition.DENY

    def test_on_breach_can_escalate_instead_of_deny(self) -> None:
        rule = allow_rule(
            params={"price": ParamConstraint(max=500)},
            on_breach=Disposition.REQUIRE_APPROVAL,
        )
        engine = make_engine([rule])
        evaluation = engine.evaluate("a", "t", {"price": 900})
        assert evaluation.disposition is Disposition.REQUIRE_APPROVAL

    def test_invalid_regex_is_rejected_at_load_time(self) -> None:
        with pytest.raises(ValidationError):
            ParamConstraint(pattern="([unclosed")


class TestWhereClauses:
    """`where` selects which calls a rule covers; `params` enforces limits."""

    def test_rule_applies_when_predicate_holds(self) -> None:
        rule = allow_rule(
            "flag-watchlist",
            disposition=Disposition.ALLOW_WITH_FLAG,
            where={"destination": ParamConstraint(allowed=["KTM"])},
        )
        engine = make_engine([rule])
        evaluation = engine.evaluate("a", "book_flight", {"destination": "KTM"})
        assert evaluation.disposition is Disposition.ALLOW_WITH_FLAG

    def test_rule_is_inert_when_predicate_fails(self) -> None:
        rule = allow_rule(where={"destination": ParamConstraint(allowed=["KTM"])})
        engine = make_engine([rule])
        evaluation = engine.evaluate("a", "book_flight", {"destination": "SIN"})
        assert evaluation.disposition is Disposition.DENY
        assert evaluation.matched_rules == []

    def test_omitted_parameter_means_not_selected_not_breached(self) -> None:
        rule = allow_rule(where={"destination": ParamConstraint(allowed=["KTM"])})
        engine = make_engine([rule])
        evaluation = engine.evaluate("a", "book_flight", {})
        assert evaluation.disposition is Disposition.DENY
        assert "deny by default" in evaluation.reason

    def test_watchlist_scenario_composes_with_enforced_budget(self) -> None:
        budget = allow_rule(
            "book-within-budget",
            tools=["book_flight"],
            params={"price": ParamConstraint(max=500)},
        )
        watchlist = allow_rule(
            "flag-watchlist",
            tools=["book_flight"],
            disposition=Disposition.ALLOW_WITH_FLAG,
            where={"destination": ParamConstraint(allowed=["KTM"])},
        )
        engine = make_engine([budget, watchlist])

        ordinary = engine.evaluate("a", "book_flight", {"price": 450, "destination": "SIN"})
        assert ordinary.disposition is Disposition.ALLOW

        flagged = engine.evaluate("a", "book_flight", {"price": 450, "destination": "KTM"})
        assert flagged.disposition is Disposition.ALLOW_WITH_FLAG

        over_budget = engine.evaluate("a", "book_flight", {"price": 812, "destination": "KTM"})
        assert over_budget.disposition is Disposition.DENY


class TestPrecedence:
    def test_deny_beats_allow_when_both_match(self) -> None:
        engine = make_engine(
            [
                allow_rule("allow-all"),
                Rule(id="deny-refunds", tools=["refund"], disposition=Disposition.DENY),
            ]
        )
        evaluation = engine.evaluate("a", "refund")
        assert evaluation.disposition is Disposition.DENY
        assert "deny-refunds" in evaluation.reason
        assert set(evaluation.matched_rules) == {"allow-all", "deny-refunds"}

    def test_flag_beats_plain_allow(self) -> None:
        engine = make_engine(
            [
                allow_rule("allow-all"),
                Rule(
                    id="flag-risky",
                    tools=["book_flight"],
                    disposition=Disposition.ALLOW_WITH_FLAG,
                ),
            ]
        )
        assert engine.evaluate("a", "book_flight").disposition is Disposition.ALLOW_WITH_FLAG


class TestTimeWindows:
    MONDAY_NOON = datetime(2026, 7, 6, 12, 0, tzinfo=UTC)
    MONDAY_NIGHT = datetime(2026, 7, 6, 23, 30, tzinfo=UTC)

    def test_rule_applies_inside_window(self) -> None:
        window = TimeWindow(start="09:00", end="17:00")  # type: ignore[arg-type]
        engine = make_engine([allow_rule(when=window)])
        assert engine.evaluate("a", "t", now=self.MONDAY_NOON).disposition is Disposition.ALLOW

    def test_rule_is_inert_outside_window(self) -> None:
        window = TimeWindow(start="09:00", end="17:00")  # type: ignore[arg-type]
        engine = make_engine([allow_rule(when=window)])
        evaluation = engine.evaluate("a", "t", now=self.MONDAY_NIGHT)
        assert evaluation.disposition is Disposition.DENY
        assert "deny by default" in evaluation.reason

    def test_overnight_window_wraps_midnight(self) -> None:
        window = TimeWindow(start="22:00", end="06:00")  # type: ignore[arg-type]
        engine = make_engine([allow_rule(when=window)])
        assert engine.evaluate("a", "t", now=self.MONDAY_NIGHT).disposition is Disposition.ALLOW
        assert engine.evaluate("a", "t", now=self.MONDAY_NOON).disposition is Disposition.DENY

    def test_day_filter(self) -> None:
        window = TimeWindow(days=["mon", "tue"])
        assert window.contains(self.MONDAY_NOON)
        sunday = datetime(2026, 7, 5, 12, 0, tzinfo=UTC)
        assert not window.contains(sunday)

    def test_timezone_is_respected(self) -> None:
        # 23:30 UTC on Monday is 07:30 Tuesday in Singapore.
        window = TimeWindow(days=["tue"], timezone="Asia/Singapore")
        assert window.contains(self.MONDAY_NIGHT)

    def test_unknown_day_name_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TimeWindow(days=["monday"])

    def test_unknown_timezone_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TimeWindow(timezone="Mars/Olympus_Mons")


class TestAutonomyTiers:
    TOOLS: ClassVar[dict[str, ToolSpec]] = {
        "search_flights": ToolSpec(mutating=False),
        "book_flight": ToolSpec(mutating=True),
    }

    def test_read_only_allows_non_mutating_without_rules(self) -> None:
        engine = make_engine(tools=self.TOOLS)
        evaluation = engine.evaluate("a", "search_flights", tier=AutonomyTier.READ_ONLY)
        assert evaluation.disposition is Disposition.ALLOW

    def test_read_only_denies_mutating_even_with_allow_rule(self) -> None:
        engine = make_engine([allow_rule()], tools=self.TOOLS)
        evaluation = engine.evaluate("a", "book_flight", tier=AutonomyTier.READ_ONLY)
        assert evaluation.disposition is Disposition.DENY
        assert "read_only" in evaluation.reason

    def test_supervised_escalates_mutating_to_approval(self) -> None:
        engine = make_engine(tools=self.TOOLS)
        evaluation = engine.evaluate("a", "book_flight", tier=AutonomyTier.SUPERVISED)
        assert evaluation.disposition is Disposition.REQUIRE_APPROVAL

    def test_supervised_caps_an_explicit_allow_on_mutating(self) -> None:
        engine = make_engine([allow_rule()], tools=self.TOOLS)
        evaluation = engine.evaluate("a", "book_flight", tier=AutonomyTier.SUPERVISED)
        assert evaluation.disposition is Disposition.REQUIRE_APPROVAL
        assert "caps" in evaluation.reason

    def test_supervised_allows_non_mutating(self) -> None:
        engine = make_engine(tools=self.TOOLS)
        evaluation = engine.evaluate("a", "search_flights", tier=AutonomyTier.SUPERVISED)
        assert evaluation.disposition is Disposition.ALLOW

    def test_governed_denies_without_rules(self) -> None:
        engine = make_engine(tools=self.TOOLS)
        evaluation = engine.evaluate("a", "book_flight", tier=AutonomyTier.GOVERNED)
        assert evaluation.disposition is Disposition.DENY

    def test_governed_follows_rules_as_written(self) -> None:
        engine = make_engine([allow_rule()], tools=self.TOOLS)
        evaluation = engine.evaluate("a", "book_flight", tier=AutonomyTier.GOVERNED)
        assert evaluation.disposition is Disposition.ALLOW

    def test_human_only_escalates_everything(self) -> None:
        engine = make_engine([allow_rule()], tools=self.TOOLS)
        evaluation = engine.evaluate("a", "search_flights", tier=AutonomyTier.HUMAN_ONLY)
        assert evaluation.disposition is Disposition.REQUIRE_APPROVAL

    def test_human_only_never_softens_a_deny(self) -> None:
        engine = make_engine(
            [Rule(id="deny-refunds", tools=["refund"], disposition=Disposition.DENY)]
        )
        evaluation = engine.evaluate("a", "refund", tier=AutonomyTier.HUMAN_ONLY)
        assert evaluation.disposition is Disposition.DENY

    def test_undeclared_tool_is_treated_as_mutating(self) -> None:
        engine = make_engine(tools=self.TOOLS)
        evaluation = engine.evaluate("a", "mystery_tool", tier=AutonomyTier.READ_ONLY)
        assert evaluation.disposition is Disposition.DENY

    def test_tier_is_recorded_on_the_evaluation(self) -> None:
        engine = make_engine(tools=self.TOOLS)
        evaluation = engine.evaluate("a", "search_flights", tier=AutonomyTier.READ_ONLY)
        assert evaluation.tier == "read_only"


class TestPolicyLoading:
    SAMPLE = """\
version: 3
name: travel-demo
tools:
  search_flights: {mutating: false}
  book_flight: {mutating: true}
rules:
  - id: allow-search
    agents: [trip-planner]
    tools: [search_flights]
    disposition: allow
  - id: cap-booking-price
    agents: [trip-planner]
    tools: [book_flight]
    disposition: allow
    params:
      price: {max: 500}
"""

    def write_sample(self, tmp_path: Path) -> Path:
        path = tmp_path / "policy.yaml"
        path.write_text(self.SAMPLE)
        return path

    def test_from_file_loads_rules_and_records_provenance(self, tmp_path: Path) -> None:
        engine = PolicyEngine.from_file(self.write_sample(tmp_path))
        evaluation = engine.evaluate("trip-planner", "search_flights")
        assert evaluation.disposition is Disposition.ALLOW
        assert evaluation.policy_version == "3"
        assert evaluation.policy_digest is not None
        assert len(evaluation.policy_digest) == 64

    def test_digest_changes_when_policy_text_changes(self, tmp_path: Path) -> None:
        first = PolicyEngine.from_file(self.write_sample(tmp_path))
        path = tmp_path / "policy2.yaml"
        path.write_text(self.SAMPLE.replace("max: 500", "max: 900"))
        second = PolicyEngine.from_file(path)
        assert first.digest != second.digest

    def test_loaded_constraints_are_enforced(self, tmp_path: Path) -> None:
        engine = PolicyEngine.from_file(self.write_sample(tmp_path))
        over_limit = engine.evaluate("trip-planner", "book_flight", {"price": 812})
        assert over_limit.disposition is Disposition.DENY
        in_budget = engine.evaluate("trip-planner", "book_flight", {"price": 450})
        assert in_budget.disposition is Disposition.ALLOW

    def test_duplicate_rule_ids_rejected(self) -> None:
        with pytest.raises(ValidationError, match="duplicate rule id"):
            Policy(version="1", rules=[allow_rule("dup"), allow_rule("dup")])

    def test_unknown_policy_keys_rejected(self) -> None:
        with pytest.raises(ValidationError):
            Policy.model_validate({"version": "1", "ruels": []})
