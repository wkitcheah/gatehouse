"""Tests for the JSONL audit log."""

import json
from datetime import UTC
from pathlib import Path

import pytest

from gatehouse.audit import AuditLog, AuditRecord, digest_params
from gatehouse.dispositions import Disposition, Evaluation


def make_record(agent_id: str = "trip-planner", **overrides: object) -> AuditRecord:
    fields: dict[str, object] = {
        "agent_id": agent_id,
        "tool": "book_flight",
        "params_digest": digest_params({"price": 450}),
        "disposition": Disposition.ALLOW,
        "reason": "rule 'book-within-budget' matched",
        "latency_ms": 0.3,
    }
    fields.update(overrides)
    return AuditRecord.model_validate(fields)


class TestDigestParams:
    def test_is_deterministic(self) -> None:
        assert digest_params({"a": 1, "b": "x"}) == digest_params({"a": 1, "b": "x"})

    def test_ignores_key_order(self) -> None:
        assert digest_params({"a": 1, "b": 2}) == digest_params({"b": 2, "a": 1})

    def test_differs_for_different_values(self) -> None:
        assert digest_params({"price": 450}) != digest_params({"price": 451})

    def test_handles_non_json_values(self) -> None:
        digest = digest_params({"when": object()})
        assert len(digest) == 64


class TestAuditLog:
    def test_write_then_read_roundtrips(self, tmp_path: Path) -> None:
        log = AuditLog(tmp_path / "audit.jsonl")
        record = make_record()
        log.write(record)
        (read_back,) = log.records()
        assert read_back == record

    def test_each_record_is_one_json_line(self, tmp_path: Path) -> None:
        path = tmp_path / "audit.jsonl"
        log = AuditLog(path)
        log.write(make_record())
        log.write(make_record(agent_id="expense-bot"))
        lines = path.read_text().splitlines()
        assert len(lines) == 2
        assert all(json.loads(line)["tool"] == "book_flight" for line in lines)

    def test_appends_across_instances(self, tmp_path: Path) -> None:
        path = tmp_path / "audit.jsonl"
        AuditLog(path).write(make_record())
        AuditLog(path).write(make_record())
        assert len(list(AuditLog(path).records())) == 2

    def test_missing_file_reads_as_empty(self, tmp_path: Path) -> None:
        assert list(AuditLog(tmp_path / "absent.jsonl").records()) == []

    def test_corrupt_line_fails_loudly_with_location(self, tmp_path: Path) -> None:
        path = tmp_path / "audit.jsonl"
        log = AuditLog(path)
        log.write(make_record())
        path.open("a").write('{"not": "an audit record"}\n')
        with pytest.raises(ValueError, match=r"audit\.jsonl:2"):
            list(log.records())

    def test_tail_returns_most_recent_oldest_first(self, tmp_path: Path) -> None:
        log = AuditLog(tmp_path / "audit.jsonl")
        for index in range(5):
            log.write(make_record(tool=f"tool_{index}"))
        tail = log.tail(2)
        assert [record.tool for record in tail] == ["tool_3", "tool_4"]

    def test_stats_counts_by_disposition_agent_and_tool(self, tmp_path: Path) -> None:
        log = AuditLog(tmp_path / "audit.jsonl")
        log.write(make_record())
        log.write(make_record(disposition=Disposition.DENY))
        log.write(make_record(agent_id="expense-bot", tool="file_expense"))
        stats = log.stats()
        assert stats.total == 3
        assert stats.by_disposition == {"allow": 2, "deny": 1}
        assert stats.by_agent == {"trip-planner": 2, "expense-bot": 1}
        assert stats.by_tool == {"book_flight": 2, "file_expense": 1}


class TestFromEvaluation:
    def test_carries_evaluation_fields_and_digests_params(self) -> None:
        evaluation = Evaluation(
            disposition=Disposition.DENY,
            reason="rule 'cap-price': parameter 'price' = 812 exceeds the maximum 500.0",
            agent_id="trip-planner",
            tool="book_flight",
            matched_rules=["cap-price"],
            tier="governed",
            policy_version="3",
            policy_digest="abc123",
        )
        params = {"price": 812, "destination": "SIN"}
        record = AuditRecord.from_evaluation(evaluation, params=params, latency_ms=0.42)
        assert record.disposition is Disposition.DENY
        assert record.timestamp == evaluation.evaluated_at
        assert record.timestamp.tzinfo is UTC
        assert record.params_digest == digest_params(params)
        assert record.matched_rules == ["cap-price"]
        assert record.policy_version == "3"
        assert record.latency_ms == 0.42
        assert record.approval_outcome is None

    def test_raw_parameters_never_appear_in_the_log(self, tmp_path: Path) -> None:
        evaluation = Evaluation(
            disposition=Disposition.ALLOW,
            reason="rule 'allow-search' matched",
            agent_id="trip-planner",
            tool="search_flights",
        )
        path = tmp_path / "audit.jsonl"
        log = AuditLog(path)
        log.write(
            AuditRecord.from_evaluation(
                evaluation, params={"traveller_passport": "E1234567X"}, latency_ms=0.1
            )
        )
        assert "E1234567X" not in path.read_text()
