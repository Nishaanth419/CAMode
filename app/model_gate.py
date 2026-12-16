"""Admission control, retries and time budgets for model calls.

Every provider has a limit on the calls it takes at once: one Ollama runs ``OLLAMA_NUM_PARALLEL`` requests and
queues the rest, and an API provider answers a burst beyond its rate limit with HTTP 429. Without a limit here,
fifty people asking together would all wait on the model, or all fail. Instead:

- **A process-wide queue per provider.** At most ``concurrency(provider)`` calls to one provider are in flight:
  Ollama ``MODEL_CONCURRENCY`` (else ``OLLAMA_NUM_PARALLEL``, else 1), an API provider
  ``MODEL_CONCURRENCY_<PROVIDER>`` (``MODEL_CONCURRENCY_OPENROUTER``, ``MODEL_CONCURRENCY_GROQ``,
  ``MODEL_CONCURRENCY_OPENAI``; default 4).
  A chat waits at most ``MODEL_QUEUE_SECONDS`` (20) for its first slot of a provider; when none frees up it
  fails fast with ``ModelBusy`` (HTTP 503 with ``Retry-After``) instead of hanging. Once a chat has had a
  slot, later calls of the same answer to that provider wait as long as its budget allows, so an answer is
  not abandoned halfway.
- **One retry of a model call.** HTTP 429, 502, 503 or 504, or a read timeout, is asked again once, after
  ``Retry-After`` (capped at ``MAX_RETRY_WAIT_SECONDS``) or ``BACKOFF_SECONDS``, when the budget leaves room.
  The slot is given back while it waits. ``retry_listener`` hears each retry (``agent.run_agent`` records it
  as a ``retry`` event). Other errors are not retried: a 400 or 500 is usually the model's own tool call,
  which the agent handles itself, and a connection refused will not be different a second later.
- **A budget per chat.** ``chat_budget()`` (``main.chat``) gives the whole answer ``CHAT_DEADLINE_SECONDS``
  (240; streamed answers keep the connection alive, so only a silent non-streamed request needs it below the proxy's timeout); every model call is cut off when it runs out (``DeadlineReached``).
  ``call_deadline()`` narrows it further for a stretch of the answer (the general agent's own deadline).
- **The last good call.** ``status()`` reports when a model call last succeeded, for the admin page.

The queue and the budgets live in this process's memory: CA Mode runs one worker (``db.claim_single_process``).
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import math
import os
import time
import weakref
from email.utils import parsedate_to_datetime
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Final, TypeVar

import httpx

T = TypeVar("T")

logger = logging.getLogger(__name__)

# An API provider's default limit of calls at once; its rate limit (tier) decides the right number.
DEFAULT_CLOUD_CONCURRENCY: Final = 4
RETRY_STATUSES: Final = frozenset({429, 502, 503, 504})
# Wait before the retry when the provider names no Retry-After. The scripted evals set it to 0.
BACKOFF_SECONDS = 1.5
# A provider asking for a longer wait is down or out of quota for now: fail (and fail over) instead.
MAX_RETRY_WAIT_SECONDS: Final = 20
# The retry needs this much of the budget left after its wait to be worth sending.
MIN_RETRY_SECONDS: Final = 10
# Room a failover to AI_FALLBACK_PROVIDER needs (agent.MIN_FAILOVER_SECONDS). A timed-out call is retried only when a
# second attempt as long as the first would still leave this much: a cloud call that hangs for its whole 120 s read
# timeout in a 240 s budget is then not retried, and the fallback answers instead of the chat running out of time.
FAILOVER_RESERVE_SECONDS: Final = 20


def _env_number(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default
    return value if value > 0 else default


def concurrency(provider: str = "ollama") -> int:
    """Model calls a provider takes at once.

    Ollama: ``MODEL_CONCURRENCY``, else ``OLLAMA_NUM_PARALLEL``, else 1. An API provider:
    ``MODEL_CONCURRENCY_<PROVIDER>`` (for example ``MODEL_CONCURRENCY_GROQ``), else ``DEFAULT_CLOUD_CONCURRENCY``.
    """
    if provider == "ollama":
        raw, default = os.getenv("MODEL_CONCURRENCY", "").strip() or os.getenv("OLLAMA_NUM_PARALLEL", "").strip(), 1
    else:
        raw, default = os.getenv(f"MODEL_CONCURRENCY_{provider.upper()}", "").strip(), DEFAULT_CLOUD_CONCURRENCY
    try:
        return max(1, int(raw)) if raw else default
    except ValueError:
        return default


def queue_seconds() -> float:
    return _env_number("MODEL_QUEUE_SECONDS", 20)


def chat_deadline_seconds() -> float:
    return _env_number("CHAT_DEADLINE_SECONDS", 240)


class ModelBusy(Exception):
    """Every model slot stayed taken for the whole wait: ask again shortly."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(
            "The assistant is busy answering other people right now. Try again in about "
            f"{retry_after_seconds} seconds."
        )


class DeadlineReached(Exception):
    """The answer's time budget ran out before this model call could finish."""


@dataclass(slots=True)
class _Budget:
    deadline: float  # time.monotonic()
    # Providers this chat has had a slot of; a chat that fails over still queues for the fallback's first slot.
    admitted: set[str] = field(default_factory=set)


_budget: contextvars.ContextVar[_Budget | None] = contextvars.ContextVar("model_budget", default=None)
_call_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar("model_call_deadline", default=None)
_wait_listener: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar(
    "model_wait_listener", default=None
)
_retry_listener: contextvars.ContextVar[Callable[[dict[str, Any]], None] | None] = contextvars.ContextVar(
    "model_retry_listener", default=None
)
# asyncio primitives belong to one event loop; the tests start several.
_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, tuple[int, asyncio.Semaphore]]] = (
    weakref.WeakKeyDictionary()
)
_last_success: dict[str, float] = {}
_waiting: dict[str, int] = {}


@contextmanager
def chat_budget(seconds: float | None = None) -> Iterator[None]:
    """Give the model calls made inside this block (one chat answer) ``seconds`` in all."""
    token = _budget.set(_Budget(time.monotonic() + (seconds if seconds is not None else chat_deadline_seconds())))
    try:
        yield
    finally:
        _budget.reset(token)


@contextmanager
def call_deadline(deadline: float | None) -> Iterator[None]:
    """Cut off model calls inside this block at ``deadline`` (``time.monotonic()``); None changes nothing."""
    token = _call_deadline.set(deadline)
    try:
        yield
    finally:
        _call_deadline.reset(token)


@contextmanager
def wait_listener(callback: Callable[[], None] | None) -> Iterator[None]:
    """Tell ``callback`` once per model call inside this block that has to wait for a slot; None changes nothing."""
    token = _wait_listener.set(callback)
    try:
        yield
    finally:
        _wait_listener.reset(token)


@contextmanager
def retry_listener(callback: Callable[[dict[str, Any]], None] | None) -> Iterator[None]:
    """Tell ``callback`` about each model call inside this block that is retried: ``{reason, detail}``."""
    token = _retry_listener.set(callback)
    try:
        yield
    finally:
        _retry_listener.reset(token)


def remaining() -> float | None:
    """Seconds left for model calls here (the chat budget or a narrower deadline), or None when unbounded."""
    budget = _budget.get()
    ends = [end for end in (budget.deadline if budget else None, _call_deadline.get()) if end is not None]
    return min(ends) - time.monotonic() if ends else None


def _semaphore(provider: str) -> asyncio.Semaphore:
    by_provider = _slots.setdefault(asyncio.get_running_loop(), {})
    size = concurrency(provider)
    current = by_provider.get(provider)
    if current is None or current[0] != size:
        current = (size, asyncio.Semaphore(size))
        by_provider[provider] = current
    return current[1]


def retry_after_seconds(response: Any) -> float | None:
    """The wait a response asks for: ``Retry-After`` as seconds or an HTTP date, or ``retry-after-ms``."""
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw_ms = str(headers.get("retry-after-ms") or "").strip()
    if raw_ms:
        try:
            return max(0.0, float(raw_ms) / 1000)
        except ValueError:
            pass
    raw = str(headers.get("retry-after") or "").strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(raw).timestamp() - time.time())
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


async def _admitted_call(provider: str, request: Callable[[], Awaitable[T]]) -> T:
    """One try: a slot of ``provider``'s queue, then the request within the time budget."""
    budget = _budget.get()
    left = remaining()
    if left is not None and left <= 0:
        raise DeadlineReached
    semaphore = _semaphore(provider)
    # A chat already under way waits as long as its budget allows; a new one only for the queue wait.
    if budget is not None and provider in budget.admitted:
        wait, busy = left, False
    else:
        wait, busy = queue_seconds(), True
        if left is not None and left < wait:
            wait, busy = left, False
    listener = _wait_listener.get()
    if listener is not None and semaphore.locked():
        try:
            listener()
        except Exception:
            logger.warning("model_wait_listener_failed", exc_info=True)
    _waiting[provider] = _waiting.get(provider, 0) + 1
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=wait)
    except TimeoutError:
        if busy:
            raise ModelBusy(retry_after_seconds=max(5, math.ceil(queue_seconds()))) from None
        raise DeadlineReached from None
    finally:
        _waiting[provider] -= 1
    if budget is not None:
        budget.admitted.add(provider)
    try:
        left = remaining()
        if left is None:
            return await request()
        if left <= 0:
            raise DeadlineReached
        try:
            return await asyncio.wait_for(request(), timeout=left)
        except TimeoutError:
            raise DeadlineReached from None
    finally:
        semaphore.release()


def _retry_wait(response: Any) -> float | None:
    """Seconds to wait before asking again, or None when this response is not worth a retry."""
    if getattr(response, "status_code", None) not in RETRY_STATUSES:
        return None
    asked = retry_after_seconds(response)
    if asked is not None and asked > MAX_RETRY_WAIT_SECONDS:
        return None
    return asked if asked is not None else BACKOFF_SECONDS


def _budget_allows(wait: float, reserve: float = MIN_RETRY_SECONDS) -> bool:
    left = remaining()
    return left is None or left - wait >= reserve


def _notify_retry(provider: str, reason: str, detail: str) -> None:
    logger.warning("model_call_retry", extra={"provider": provider, "reason": reason})
    listener = _retry_listener.get()
    if listener is None:
        return
    try:
        listener({"reason": reason, "detail": detail})
    except Exception:
        logger.warning("model_retry_listener_failed", exc_info=True)


async def call(provider: str, request: Callable[[], Awaitable[T]], *, retry: bool = True) -> T:
    """Run one model HTTP call under the provider's queue and the time budget, retried once when transient.

    Raises ``ModelBusy`` when no slot frees up within the wait, ``DeadlineReached`` when the budget is spent
    before or during the call. A 429/502/503/504 or a read timeout is retried once (``retry=False`` turns that
    off: the router has the keyword rules instead); a second failure is returned or raised as it is. A response
    that is not an error marks the provider as last answering now.
    """
    started = time.monotonic()
    try:
        response = await _admitted_call(provider, request)
    except httpx.TimeoutException as exc:
        # A connect timeout is a host that is down or asleep: asking again only doubles the wait.
        took = time.monotonic() - started
        if (not retry or isinstance(exc, httpx.ConnectTimeout)
                or not _budget_allows(BACKOFF_SECONDS + took, FAILOVER_RESERVE_SECONDS)):
            raise
        _notify_retry(provider, "model_retry", f"the {provider} call timed out; asked again")
        await asyncio.sleep(BACKOFF_SECONDS)
        response = await _admitted_call(provider, request)
    else:
        wait = _retry_wait(response) if retry else None
        if wait is not None and _budget_allows(wait):
            _notify_retry(provider, "model_retry",
                          f"{provider} answered HTTP {response.status_code}; asked again after {wait:g} s")
            await asyncio.sleep(wait)
            response = await _admitted_call(provider, request)
    if getattr(response, "is_success", True):
        _last_success[provider] = time.time()
    return response


def status() -> dict[str, Any]:
    """For the admin page: the queue's size, how many calls wait now, and each provider's last good answer.

    ``concurrency`` and ``waiting`` are those of the default provider (``AI_PROVIDER``); ``providers`` has each
    provider's own."""
    default = os.getenv("AI_PROVIDER", "ollama").strip().lower() or "ollama"
    names = sorted({default, "ollama", "groq", "openai", "openrouter", *_waiting})
    return {
        "concurrency": concurrency(default),
        "waiting": _waiting.get(default, 0),
        "providers": {name: {"concurrency": concurrency(name), "waiting": _waiting.get(name, 0)} for name in names},
        "lastSuccessAt": {provider: round(at * 1000) for provider, at in _last_success.items()},
    }


def reset() -> None:
    """Forget the last successful calls (tests)."""
    _last_success.clear()
