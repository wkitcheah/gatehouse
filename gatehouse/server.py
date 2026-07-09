"""Local web dashboard server: the gate's evidence, watchable.

The server does not evaluate anything. It observes the same files the gate
writes — the audit log, the approval queue — and serves them over REST plus
a WebSocket that pushes new audit records and approval-queue changes as they
happen, so the dashboard's live feed needs no polling. Resolving an approval
from the dashboard goes through the same queue (and is audited the same way)
as ``gatehouse approve`` in a terminal.

Requires the ``ui`` extra (``pip install gatehouse-ai[ui]``). No
authentication: this binds to localhost for a single operator, and v0.1
makes no pretence otherwise.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

import gatehouse
from gatehouse.approvals import (
    AlreadyResolvedError,
    AmbiguousApprovalError,
    ApprovalQueue,
    UnknownApprovalError,
)
from gatehouse.audit import AuditLog, AuditRecord
from gatehouse.policy import PolicyEngine
from gatehouse.registry import Registry
from gatehouse.testing import discover, run_file

STATIC_DIR = Path(__file__).parent / "ui"


@dataclass
class ServerConfig:
    """Where the dashboard finds the gate's files."""

    policy_path: Path
    registry_path: Path
    audit_log_path: Path
    approvals_path: Path
    tests_path: Path | None = None
    poll_interval: float = 0.25


class Resolution(BaseModel):
    """Body of an approve/deny call: who decided and why."""

    by: str
    note: str | None = None


class _Broadcaster:
    """Fans one message out to every connected WebSocket client."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._clients.add(websocket)

    def forget(self, websocket: WebSocket) -> None:
        self._clients.discard(websocket)

    async def broadcast(self, message: dict[str, Any]) -> None:
        for websocket in list(self._clients):
            try:
                await websocket.send_json(message)
            except Exception:  # a dead client must not stop the fan-out
                self.forget(websocket)


def create_app(config: ServerConfig) -> FastAPI:
    """Build the dashboard application around one gate's files."""
    broadcaster = _Broadcaster()
    queue = ApprovalQueue(config.approvals_path, audit_log=AuditLog(config.audit_log_path))

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        watcher = asyncio.create_task(_watch(config, queue, broadcaster))
        yield
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher

    app = FastAPI(title="Gatehouse", version=gatehouse.__version__, lifespan=lifespan)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": gatehouse.__version__}

    @app.get("/api/registry")
    def registry() -> dict[str, Any]:
        return Registry.from_file(config.registry_path).model_dump(mode="json")

    @app.get("/api/policy")
    def policy() -> dict[str, Any]:
        # Re-read per request so a policy edit shows up on refresh.
        engine = PolicyEngine.from_file(config.policy_path)
        document = engine.policy.model_dump(mode="json")
        document["digest"] = engine.digest
        return document

    @app.get("/api/audit/records")
    def audit_records(limit: int = 100) -> list[dict[str, Any]]:
        log = AuditLog(config.audit_log_path)
        return [record.model_dump(mode="json") for record in log.tail(limit)]

    @app.get("/api/audit/stats")
    def audit_stats() -> dict[str, Any]:
        return AuditLog(config.audit_log_path).stats().model_dump(mode="json")

    @app.get("/api/approvals")
    def approvals() -> list[dict[str, Any]]:
        return [request.model_dump(mode="json") for request in queue.pending()]

    @app.post("/api/approvals/{request_id}/approve")
    def approve(request_id: str, body: Resolution) -> dict[str, Any]:
        return _resolve(queue, request_id, body, approving=True)

    @app.post("/api/approvals/{request_id}/deny")
    def deny(request_id: str, body: Resolution) -> dict[str, Any]:
        return _resolve(queue, request_id, body, approving=False)

    @app.get("/api/tests")
    def tests() -> list[dict[str, Any]]:
        if config.tests_path is None:
            return []
        reports: list[dict[str, Any]] = []
        for file in discover([config.tests_path]):
            try:
                results = run_file(file)
            except (ValidationError, ValueError, OSError) as exc:
                reports.append({"file": str(file), "error": str(exc), "scenarios": []})
                continue
            reports.append(
                {
                    "file": str(file),
                    "error": None,
                    "scenarios": [
                        {
                            "name": result.scenario.name,
                            "passed": result.passed,
                            "failure": result.failure,
                            "expected": result.scenario.expect.value,
                            "got": result.evaluation.disposition.value,
                        }
                        for result in results
                    ],
                }
            )
        return reports

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await broadcaster.connect(websocket)
        try:
            while True:
                await websocket.receive_text()  # clients only listen; drain pings
        except WebSocketDisconnect:
            broadcaster.forget(websocket)

    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")
    else:

        @app.get("/")
        def index() -> dict[str, str]:
            return {
                "gatehouse": gatehouse.__version__,
                "hint": "UI assets are not built; the API lives under /api/*",
            }

    return app


def _resolve(
    queue: ApprovalQueue, request_id: str, body: Resolution, *, approving: bool
) -> dict[str, Any]:
    try:
        if approving:
            request = queue.approve(request_id, by=body.by, note=body.note)
        else:
            request = queue.deny(request_id, by=body.by, note=body.note)
    except UnknownApprovalError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AmbiguousApprovalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AlreadyResolvedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return request.model_dump(mode="json")


async def _watch(config: ServerConfig, queue: ApprovalQueue, broadcaster: _Broadcaster) -> None:
    """Push audit-log growth and approval-queue changes to WebSocket clients.

    Streaming starts at the log's current end: history is REST's job, the
    socket carries only what happens from now on.
    """
    audit_path = config.audit_log_path
    offset = audit_path.stat().st_size if audit_path.exists() else 0
    pending_ids: list[str] | None = None

    while True:
        lines, offset = _read_new_lines(audit_path, offset)
        for line in lines:
            try:
                record = AuditRecord.model_validate_json(line)
            except ValidationError as exc:
                await broadcaster.broadcast({"type": "watch_error", "detail": str(exc)})
                continue
            await broadcaster.broadcast(
                {"type": "audit_record", "record": record.model_dump(mode="json")}
            )

        pending = queue.pending()
        snapshot = sorted(request.id for request in pending)
        if snapshot != pending_ids:
            pending_ids = snapshot
            await broadcaster.broadcast(
                {
                    "type": "approvals",
                    "pending": [request.model_dump(mode="json") for request in pending],
                }
            )

        await asyncio.sleep(config.poll_interval)


def _read_new_lines(path: Path, offset: int) -> tuple[list[str], int]:
    """Complete new lines appended past ``offset``, and the new offset.

    A partially written trailing line stays unconsumed until its newline
    arrives; a shrunken file (rotation) restarts from the beginning.
    """
    if not path.exists():
        return [], offset
    size = path.stat().st_size
    if size < offset:
        offset = 0
    if size == offset:
        return [], offset
    with path.open("rb") as handle:
        handle.seek(offset)
        chunk = handle.read()
    text = chunk.decode("utf-8")
    last_newline = text.rfind("\n")
    if last_newline == -1:
        return [], offset
    complete = text[: last_newline + 1]
    lines = [line for line in complete.splitlines() if line.strip()]
    return lines, offset + len(complete.encode("utf-8"))
