"""A hard token budget for live eval runs (``--max-tokens-total``), so a nightly run has a cost cap.

Every model call goes through ``app.model_gate.call``: the answer model, the router, retries, repair prompts and
the planner. ``enforced()`` wraps it for the length of a run, adds each response's ``usage`` (prompt plus
completion tokens) to the total and refuses the next call once the total has reached the limit, so a run
overshoots by at most the one call in flight. A response without ``usage`` is never counted as free: it is
charged ``MISSING_USAGE_CHARGE`` tokens and reported.

The scripts check ``TokenBudget.exceeded`` after each case, stop there and exit with status 2: the refused call
surfaces inside the agent as a failed model call, which the agent may report as an ordinary error.
"""

from __future__ import annotations

import argparse
import contextlib
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any, Final, TypeVar

from app import model_gate

T = TypeVar("T")

# Charged for a response that reports no token usage (an assumption, larger than a typical answer call).
MISSING_USAGE_CHARGE: Final = 8000
EXIT_OVER_BUDGET: Final = 2


class TokenBudgetExceeded(RuntimeError):
    """A model call refused because the run's token budget is spent."""


@dataclass(slots=True)
class TokenBudget:
    limit: int | None
    spent: int = 0
    calls: int = 0
    missing_usage: int = 0
    refused: int = 0

    @property
    def exceeded(self) -> bool:
        return self.limit is not None and self.spent >= self.limit

    def charge(self, response: Any) -> None:
        self.calls += 1
        usage = None
        with contextlib.suppress(Exception):  # A body that is not JSON, or a response that is not HTTP.
            usage = response.json().get("usage")
        tokens = None
        if isinstance(usage, dict):
            parts = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
            if all(isinstance(part, int) for part in parts):
                tokens = sum(parts)
            elif isinstance(usage.get("total_tokens"), int):
                tokens = usage["total_tokens"]
        if tokens is None:
            self.missing_usage += 1
            tokens = MISSING_USAGE_CHARGE
        self.spent += tokens

    def report(self) -> str:
        cap = f" of {self.limit:,}" if self.limit is not None else ""
        missing = f", {self.missing_usage} without usage (charged {MISSING_USAGE_CHARGE:,} each)" if self.missing_usage else ""
        refused = f", {self.refused} refused over budget" if self.refused else ""
        return f"tokens {self.spent:,}{cap} over {self.calls} model calls{missing}{refused}"

    def summary(self) -> dict[str, Any]:
        return {"limit": self.limit, "spent": self.spent, "calls": self.calls, "missingUsage": self.missing_usage,
                "refused": self.refused, "exceeded": self.exceeded}


def add_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--max-tokens-total", type=int, default=None, metavar="N",
                        help="stop and fail (exit 2) once the run's model calls have used N tokens")


@contextlib.contextmanager
def enforced(limit: int | None) -> Iterator[TokenBudget]:
    """Count every model call's tokens while the block runs, refusing calls once ``limit`` is reached."""
    budget = TokenBudget(limit)
    original = model_gate.call

    async def counted(provider: str, request: Callable[[], Awaitable[T]], *, retry: bool = True) -> T:
        if budget.exceeded:
            budget.refused += 1
            raise TokenBudgetExceeded(f"the eval token budget ({budget.limit:,}) is spent")
        response = await original(provider, request, retry=retry)
        budget.charge(response)
        return response

    model_gate.call = counted  # type: ignore[assignment]
    try:
        yield budget
    finally:
        model_gate.call = original  # type: ignore[assignment]
