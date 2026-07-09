"""Direct Python integration: gate a function call with a decorator.

For code that calls tools as plain Python functions, ``@gated`` puts the
gate in front of every call. The function's bound arguments become the
call parameters policy sees, the tool name defaults to the function name,
and a call that may not proceed raises :class:`ActionDeniedError` carrying the
full evaluation — the reason is never swallowed.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, ParamSpec, TypeVar

from gatehouse.dispositions import Disposition, Evaluation
from gatehouse.gate import Gate

P = ParamSpec("P")
R = TypeVar("R")


class ActionDeniedError(RuntimeError):
    """The gate did not let the call proceed; ``evaluation`` says why."""

    def __init__(self, evaluation: Evaluation) -> None:
        super().__init__(evaluation.reason)
        self.evaluation = evaluation


def gated(
    gate: Gate,
    *,
    agent: str,
    tool: str | None = None,
    session_id: str | None = None,
    wait_for_approval: bool = True,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Evaluate every call to the decorated function before running it.

    ``allow`` and ``allow_with_flag`` run the function (the flag is already
    in the audit log). ``deny`` raises :class:`ActionDeniedError`.
    ``require_approval`` blocks until a human resolves the request when
    ``wait_for_approval`` is true (the gate needs an approval queue for
    that), and raises :class:`ActionDeniedError` if the answer is anything but
    an approval — including the TTL expiring in silence.
    """

    def decorate(func: Callable[P, R]) -> Callable[P, R]:
        signature = inspect.signature(func)
        tool_name = tool or func.__name__

        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            params: dict[str, Any] = dict(bound.arguments)

            evaluation = gate.evaluate(agent, tool_name, params, session_id=session_id)
            if evaluation.disposition is Disposition.DENY:
                raise ActionDeniedError(evaluation)
            if evaluation.disposition is Disposition.REQUIRE_APPROVAL:
                if not wait_for_approval or evaluation.approval_request_id is None:
                    raise ActionDeniedError(evaluation)
                request = gate.await_approval(evaluation)
                if not request.approved:
                    raise ActionDeniedError(
                        evaluation.model_copy(
                            update={
                                "reason": f"{evaluation.reason}; "
                                f"approval outcome: {request.status.value}"
                            }
                        )
                    )
            return func(*args, **kwargs)

        return wrapper

    return decorate
