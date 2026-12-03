"""Optional error reports to Sentry, on only when ``SENTRY_DSN`` is set.

What leaves the server is built from an allowlist, not a blocklist: an event keeps its exception *types* and stack
frames (module, file, function, line, whether the frame is CA Mode's), the route template (``/api/chats/{chat_id}``,
never the address with its ids or query string), the HTTP method, a few harmless headers (``ALLOWED_HEADERS``), the
release (``SENTRY_RELEASE``, else the image's ``APP_REVISION``) and the environment. Everything else is dropped
before sending: exception messages (they can quote a question, a provider reply or a figure), log messages with
arguments, local variables, source lines, request bodies, query strings, cookies, other headers, breadcrumbs (log
lines carry ``user_id`` and admin email fields; HTTP breadcrumbs carry URLs), tags, extra data, user and server
names. ``send_default_pii`` is off, so the SDK never adds an IP address or user either.

Performance traces are off unless ``SENTRY_TRACES_SAMPLE_RATE`` is above 0 (default 0.02): a sampled transaction
keeps its route, timings and span names with query strings removed, and no span data.

Nothing here runs without a DSN; tests and local copies send nothing.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Final, cast

logger = logging.getLogger("ca_mode.error_reports")

ALLOWED_HEADERS: Final = frozenset({"accept", "content-type", "content-length"})
DEFAULT_TRACES_SAMPLE_RATE: Final = 0.02
_EVENT_KEYS: Final = ("event_id", "timestamp", "platform", "level", "logger", "transaction", "release", "environment",
                      "sdk", "fingerprint")
_TRANSACTION_KEYS: Final = ("event_id", "type", "timestamp", "start_timestamp", "platform", "transaction", "release",
                            "environment", "sdk", "measurements")
_FRAME_KEYS: Final = ("module", "filename", "function", "lineno", "in_app")
_TRACE_KEYS: Final = ("trace_id", "span_id", "parent_span_id", "op", "status")
_SPAN_KEYS: Final = ("trace_id", "span_id", "parent_span_id", "op", "status", "start_timestamp", "timestamp", "origin")
# A log message kept only when it is an event name such as "agent_run_failed" (no arguments, no free text).
_EVENT_NAME: Final = re.compile(r"^[a-z][a-z0-9_]{0,79}$")


def dsn() -> str:
    return os.getenv("SENTRY_DSN", "").strip()


def release() -> str | None:
    return os.getenv("SENTRY_RELEASE", "").strip() or os.getenv("APP_REVISION", "").strip() or None


def traces_sample_rate() -> float:
    try:
        rate = float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", str(DEFAULT_TRACES_SAMPLE_RATE)))
    except ValueError:
        return DEFAULT_TRACES_SAMPLE_RATE
    return min(1.0, max(0.0, rate))


def _frames(stacktrace: Any) -> dict[str, Any] | None:
    if not isinstance(stacktrace, dict) or not isinstance(stacktrace.get("frames"), list):
        return None
    return {"frames": [{key: frame[key] for key in _FRAME_KEYS if key in frame}
                       for frame in stacktrace["frames"] if isinstance(frame, dict)]}


def _exception(value: dict[str, Any]) -> dict[str, Any]:
    kept: dict[str, Any] = {key: value[key] for key in ("type", "module") if key in value}
    if isinstance(mechanism := value.get("mechanism"), dict):
        kept["mechanism"] = {key: mechanism[key] for key in ("type", "handled") if key in mechanism}
    if frames := _frames(value.get("stacktrace")):
        kept["stacktrace"] = frames
    return kept


def _request(request: Any) -> dict[str, Any] | None:
    if not isinstance(request, dict):
        return None
    kept: dict[str, Any] = {}
    if isinstance(method := request.get("method"), str):
        kept["method"] = method
    headers = request.get("headers")
    if isinstance(headers, dict):
        kept["headers"] = {name: value for name, value in headers.items()
                           if isinstance(name, str) and name.lower() in ALLOWED_HEADERS}
    return kept or None


def _trace_context(contexts: Any) -> dict[str, Any] | None:
    trace = contexts.get("trace") if isinstance(contexts, dict) else None
    if not isinstance(trace, dict):
        return None
    return {"trace": {key: trace[key] for key in _TRACE_KEYS if key in trace}}


def scrub_event(event: dict[str, Any], hint: Any = None) -> dict[str, Any]:
    """An error event rebuilt from the allowed fields only (``before_send``)."""
    kept: dict[str, Any] = {key: event[key] for key in _EVENT_KEYS if key in event}
    if isinstance(info := event.get("transaction_info"), dict) and "source" in info:
        kept["transaction_info"] = {"source": info["source"]}
    exception = event.get("exception")
    values = exception.get("values") if isinstance(exception, dict) else None
    if isinstance(values, list):
        kept["exception"] = {"values": [_exception(value) for value in values if isinstance(value, dict)]}
    logentry = event.get("logentry")
    if isinstance(logentry, dict) and not logentry.get("params") and _EVENT_NAME.match(str(logentry.get("message", ""))):
        kept["logentry"] = {"message": logentry["message"]}
    if request := _request(event.get("request")):
        kept["request"] = request
    if contexts := _trace_context(event.get("contexts")):
        kept["contexts"] = contexts
    return kept


def _span(span: dict[str, Any]) -> dict[str, Any]:
    kept: dict[str, Any] = {key: span[key] for key in _SPAN_KEYS if key in span}
    if isinstance(description := span.get("description"), str):
        kept["description"] = description.split("?", 1)[0].split("#", 1)[0][:200]
    return kept


def scrub_transaction(event: dict[str, Any], hint: Any = None) -> dict[str, Any]:
    """A performance transaction with its route, timings and span names only (``before_send_transaction``)."""
    kept: dict[str, Any] = {key: event[key] for key in _TRANSACTION_KEYS if key in event}
    if isinstance(info := event.get("transaction_info"), dict) and "source" in info:
        kept["transaction_info"] = {"source": info["source"]}
    if contexts := _trace_context(event.get("contexts")):
        kept["contexts"] = contexts
    if isinstance(spans := event.get("spans"), list):
        kept["spans"] = [_span(span) for span in spans if isinstance(span, dict)]
    if request := _request(event.get("request")):
        kept["request"] = request
    return kept


def drop_breadcrumb(crumb: dict[str, Any], hint: Any = None) -> None:
    """No breadcrumbs at all (``before_breadcrumb``): log lines and HTTP calls can carry ids, emails and URLs."""
    return None


_started = False


def capture(error: BaseException) -> None:
    """Report a caught exception (scrubbed like any event); nothing unless ``init()`` started Sentry."""
    if _started:
        import sentry_sdk

        sentry_sdk.capture_exception(error)


def init(**options: Any) -> bool:
    """Start Sentry when ``SENTRY_DSN`` is set; return whether it started. ``options`` are for tests (``transport``)."""
    global _started
    if not (address := options.pop("dsn", None) or dsn()):
        return False
    import sentry_sdk
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration
    from sentry_sdk.integrations.starlette import StarletteIntegration

    sentry_sdk.init(
        dsn=address,
        release=release(),
        environment=os.getenv("SENTRY_ENVIRONMENT", "").strip() or "production",
        server_name="ca-mode",
        send_default_pii=False,
        include_local_variables=False,
        include_source_context=False,
        max_request_body_size="never",
        max_breadcrumbs=0,
        traces_sample_rate=traces_sample_rate(),
        # The SDK types events as its own TypedDict; these take and return plain dicts of the same shape.
        before_send=cast(Any, scrub_event),
        before_send_transaction=cast(Any, scrub_transaction),
        before_breadcrumb=drop_breadcrumb,
        integrations=[
            # Route templates (/api/chats/{chat_id}) instead of addresses, which carry ids.
            StarletteIntegration(transaction_style="url"),
            FastApiIntegration(transaction_style="url"),
            # ERROR log lines with an exception become events; no log line becomes a breadcrumb.
            LoggingIntegration(level=None, event_level=logging.ERROR),
        ],
        **options,
    )
    _started = True
    logger.info("error_reports_enabled", extra={"release": release() or "unknown"})
    return True
