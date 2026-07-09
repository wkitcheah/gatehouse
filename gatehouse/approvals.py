"""Pending-approval queue: containment with a human in the loop.

When policy answers ``require_approval``, the action stops here. A request
is written to the queue with a TTL; the agent's side blocks on
:meth:`ApprovalQueue.wait` while a human resolves the request from another
process — the CLI (``gatehouse approve <id>``) or the dashboard. Expiry
fails closed: a request nobody resolves inside its TTL becomes ``expired``,
and an expired action does not run.

Storage is a directory of JSON files, one per request — local and
inspectable, no daemon, no locks beyond atomic replace. The queue stores
the full call parameters: an approver cannot make a containment decision
without seeing what they are approving. That is deliberate and different
from the audit log — the queue is short-lived operational state, the audit
log is the permanent record and keeps digests.

Every resolution (approved, denied, expired) is appended to the audit log
as its own record carrying ``approval_outcome`` and the request id; the
original evaluation record is never rewritten.
"""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from gatehouse.audit import AuditLog, AuditRecord, digest_params
from gatehouse.dispositions import Evaluation

DEFAULT_TTL = timedelta(minutes=15)


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


class ApprovalError(Exception):
    """Base for approval-queue failures."""


class UnknownApprovalError(ApprovalError):
    """No request matches the given id."""


class AmbiguousApprovalError(ApprovalError):
    """An id prefix matches more than one request."""


class AlreadyResolvedError(ApprovalError):
    """The request was resolved (or expired) before this resolution."""


class ApprovalRequest(BaseModel):
    """One held action awaiting a human decision."""

    model_config = ConfigDict(extra="forbid")

    id: str
    evaluation: Evaluation
    params: dict[str, Any]
    created_at: datetime
    expires_at: datetime
    status: ApprovalStatus = ApprovalStatus.PENDING
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    note: str | None = None

    @property
    def approved(self) -> bool:
        """Whether the held action may proceed. Everything else means no."""
        return self.status is ApprovalStatus.APPROVED


class ApprovalQueue:
    """File-backed queue of held actions, shared between processes.

    The agent's process and the approver's process see the same directory;
    resolution is a file rewrite the waiting side picks up by polling.
    ``audit_log`` is optional but should be the gate's log in real use, so
    resolutions and expiries become part of the evidence trail.
    """

    def __init__(
        self,
        path: str | Path,
        audit_log: AuditLog | None = None,
        default_ttl: timedelta = DEFAULT_TTL,
    ) -> None:
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self.audit_log = audit_log
        self.default_ttl = default_ttl

    def create(
        self,
        evaluation: Evaluation,
        params: dict[str, Any],
        *,
        ttl: timedelta | None = None,
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Hold an action: write a pending request with a deadline."""
        now = now or datetime.now(UTC)
        request = ApprovalRequest(
            id=uuid4().hex,
            evaluation=evaluation,
            params=params,
            created_at=now,
            expires_at=now + (ttl or self.default_ttl),
        )
        self._write(request)
        return request

    def get(self, request_id: str, *, now: datetime | None = None) -> ApprovalRequest:
        """Load a request by id or unambiguous id prefix, expiring it if due."""
        request = self._load(self._find(request_id))
        return self._expire_if_due(request, now or datetime.now(UTC))

    def pending(self, *, now: datetime | None = None) -> list[ApprovalRequest]:
        """All requests still awaiting a decision, oldest first.

        Overdue requests encountered on the way are marked expired (and
        audited), so the pending view never shows a request that can no
        longer be approved.
        """
        now = now or datetime.now(UTC)
        requests = []
        for file in self.path.glob("*.json"):
            request = self._expire_if_due(self._load(file), now)
            if request.status is ApprovalStatus.PENDING:
                requests.append(request)
        return sorted(requests, key=lambda request: request.created_at)

    def approve(
        self,
        request_id: str,
        *,
        by: str,
        note: str | None = None,
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Let the held action proceed."""
        return self._resolve(request_id, ApprovalStatus.APPROVED, by=by, note=note, now=now)

    def deny(
        self,
        request_id: str,
        *,
        by: str,
        note: str | None = None,
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Refuse the held action."""
        return self._resolve(request_id, ApprovalStatus.DENIED, by=by, note=note, now=now)

    def wait(self, request_id: str, *, poll_interval: float = 0.2) -> ApprovalRequest:
        """Block until the request is resolved or its TTL expires.

        This is the agent's side of containment: the action does not happen
        until a human says so, and silence is a no.
        """
        while True:
            request = self.get(request_id)
            if request.status is not ApprovalStatus.PENDING:
                return request
            time.sleep(poll_interval)

    def _resolve(
        self,
        request_id: str,
        status: ApprovalStatus,
        *,
        by: str,
        note: str | None,
        now: datetime | None,
    ) -> ApprovalRequest:
        now = now or datetime.now(UTC)
        request = self.get(request_id, now=now)
        if request.status is not ApprovalStatus.PENDING:
            raise AlreadyResolvedError(
                f"approval request {request.id} is already {request.status.value}"
            )
        resolved = request.model_copy(
            update={"status": status, "resolved_at": now, "resolved_by": by, "note": note}
        )
        self._write(resolved)
        self._audit(resolved)
        return resolved

    def _expire_if_due(self, request: ApprovalRequest, now: datetime) -> ApprovalRequest:
        if request.status is ApprovalStatus.PENDING and now >= request.expires_at:
            expired = request.model_copy(
                update={"status": ApprovalStatus.EXPIRED, "resolved_at": now}
            )
            self._write(expired)
            self._audit(expired)
            return expired
        return request

    def _audit(self, request: ApprovalRequest) -> None:
        if self.audit_log is None or request.resolved_at is None:
            return
        evaluation = request.evaluation
        if request.status is ApprovalStatus.EXPIRED:
            reason = (
                f"approval request expired unresolved "
                f"(deadline was {request.expires_at.isoformat()})"
            )
        else:
            reason = f"{request.status.value} by {request.resolved_by}"
            if request.note:
                reason += f": {request.note}"
        elapsed_ms = (request.resolved_at - request.created_at).total_seconds() * 1000
        self.audit_log.write(
            AuditRecord(
                timestamp=request.resolved_at,
                agent_id=evaluation.agent_id,
                tool=evaluation.tool,
                params_digest=digest_params(request.params),
                disposition=evaluation.disposition,
                reason=reason,
                matched_rules=evaluation.matched_rules,
                tier=evaluation.tier,
                session_id=evaluation.session_id,
                policy_version=evaluation.policy_version,
                policy_digest=evaluation.policy_digest,
                latency_ms=elapsed_ms,
                approval_outcome=request.status.value,
                approval_request_id=request.id,
            )
        )

    def _find(self, request_id: str) -> Path:
        exact = self.path / f"{request_id}.json"
        if exact.exists():
            return exact
        matches = list(self.path.glob(f"{request_id}*.json"))
        if not matches:
            raise UnknownApprovalError(f"no approval request matches '{request_id}'")
        if len(matches) > 1:
            raise AmbiguousApprovalError(
                f"'{request_id}' matches {len(matches)} requests; give more characters"
            )
        return matches[0]

    def _load(self, file: Path) -> ApprovalRequest:
        return ApprovalRequest.model_validate_json(file.read_text(encoding="utf-8"))

    def _write(self, request: ApprovalRequest) -> None:
        file = self.path / f"{request.id}.json"
        scratch = file.with_suffix(".tmp")
        scratch.write_text(request.model_dump_json(indent=2), encoding="utf-8")
        os.replace(scratch, file)
