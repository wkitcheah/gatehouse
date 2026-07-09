"""Tests for disposition types and severity resolution."""

from datetime import UTC

import pytest

from gatehouse.dispositions import Disposition, Evaluation, most_restrictive


class TestSeverity:
    def test_order_is_allow_flag_approval_deny(self) -> None:
        ordered = [
            Disposition.ALLOW,
            Disposition.ALLOW_WITH_FLAG,
            Disposition.REQUIRE_APPROVAL,
            Disposition.DENY,
        ]
        severities = [d.severity for d in ordered]
        assert severities == sorted(severities)
        assert len(set(severities)) == len(severities)

    def test_every_disposition_has_a_severity(self) -> None:
        for disposition in Disposition:
            assert isinstance(disposition.severity, int)


class TestMostRestrictive:
    def test_deny_beats_allow(self) -> None:
        assert most_restrictive([Disposition.ALLOW, Disposition.DENY]) is Disposition.DENY

    def test_approval_beats_flag(self) -> None:
        result = most_restrictive([Disposition.ALLOW_WITH_FLAG, Disposition.REQUIRE_APPROVAL])
        assert result is Disposition.REQUIRE_APPROVAL

    def test_single_candidate_is_returned(self) -> None:
        assert most_restrictive([Disposition.ALLOW]) is Disposition.ALLOW

    def test_empty_input_raises(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            most_restrictive([])


class TestEvaluation:
    def test_evaluated_at_defaults_to_aware_utc_now(self) -> None:
        evaluation = Evaluation(
            disposition=Disposition.DENY,
            reason="no rule matched",
            agent_id="agent",
            tool="tool",
        )
        assert evaluation.evaluated_at.tzinfo is UTC

    def test_serializes_disposition_as_its_string_value(self) -> None:
        evaluation = Evaluation(
            disposition=Disposition.REQUIRE_APPROVAL,
            reason="held",
            agent_id="agent",
            tool="tool",
        )
        assert evaluation.model_dump()["disposition"] == "require_approval"
