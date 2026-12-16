"""FastAPI app: account sign-in, profiles, INDmoney OAuth, MCP, snapshots, and private chat history."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from datetime import date
from typing import Any, Final, Literal
from urllib.parse import quote, urlencode, urlsplit

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import accounts, admin, agent_runs, answer_metrics, chat_stream, backup, error_reports, benchmarks, broker_history, broker_oauth, brokers, cas, chats, credits, db, fund_data, goal_planning, goal_portfolio, goal_suitability, investigations, limits, logos, logs, memory, mf_ledger, mf_returns, mf_tax, model_gate, page_views, plans, privacy, public_pages, sealing, snapshots, unlock, users, vault
from .agent import AgentRunError, PortfolioContext, SavedContext, configured_providers, default_provider, run_agent
from .context import observed_sources, request_text, retrieve_context, task_parts, wants_goal_calculator
from .chats import MAX_CHATS_PER_USER, MAX_HISTORY_MESSAGES
from .db import connect_db, initialize_db
from .mcp_client import McpAuthError, fetch_mcp_session, filter_portfolio_tools
from .users import (
    INDMONEY_REVOKE_URL,
    INDMONEY_TOKEN_URL,
    MCP_RESOURCE,
    SESSION_MAX_AGE_SECONDS,
    ProfileFields,
    get_session,
    random_token,
    save_session,
    touch_session,
)

logs.configure()
logger = logging.getLogger("ca_mode")
# Before the app is built, so Sentry (only with SENTRY_DSN) can wrap it; see app/error_reports.py for what it sends.
error_reports.init()

MCP_RESOURCE_METADATA = "https://mcp.indmoney.com/.well-known/oauth-protected-resource/mcp"
SESSION_COOKIE = "indmoney_session"
# Over HTTPS the cookies carry the __Host- prefix: the browser then refuses one set by a sibling host
# (another *.sslip.io name, say), so nobody can plant their own session in a visitor's browser.
SECURE_COOKIE_PREFIX = "__Host-"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
MAX_BODY_BYTES = 256 * 1024
# Base64 of the largest statement plus the JSON around it.
MAX_CAS_BODY_BYTES = cas.MAX_PDF_BYTES * 4 // 3 + 64 * 1024
CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://cdn.plot.ly https://challenges.cloudflare.com",
    # Plotly writes inline styles into its charts.
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data: blob:",
    "connect-src 'self'",
    "frame-src https://challenges.cloudflare.com",
    "worker-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
])
PUBLIC_DIR = Path(__file__).resolve().parent.parent / "frontend"

__all__ = [
    "app", "connect_db", "initialize_db", "get_session", "save_session", "touch_session",
    "MAX_CHATS_PER_USER", "MAX_HISTORY_MESSAGES",
]

initialize_db()
vault.check_key()
accounts.check_config()
admin.check_config()
users.encrypt_stored_secrets()


def _scheduler_enabled() -> bool:
    return os.getenv("SNAPSHOT_SCHEDULER_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    db.claim_single_process()
    # No request survives a restart: slots still reserved belong to answers that were cut off.
    await asyncio.to_thread(limits.release_stale_reservations, older_than_seconds=0)
    stop = asyncio.Event()
    task = asyncio.create_task(snapshots.run_scheduler(stop, mcp_url=MCP_RESOURCE)) if _scheduler_enabled() else None
    try:
        yield
    finally:
        # Streamed answers outlive a disconnected browser; give them time to finish and save before the loop closes.
        if _stream_tasks:
            _, pending = await asyncio.wait(set(_stream_tasks), timeout=STREAM_SHUTDOWN_WAIT_SECONDS)
            if pending:
                logger.warning("chat_stream_tasks_unfinished_at_shutdown", extra={"count": len(pending)})
        stop.set()
        if task:
            try:
                await asyncio.wait_for(task, timeout=10)
            except TimeoutError:
                task.cancel()


app = FastAPI(title="CA Mode", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


class ChatRequest(BaseModel):
    message: str
    chatId: str
    agentType: Literal["finance", "portfolio"] = "finance"
    # Omitted: the server default (AI_PROVIDER), so a bare request never picks a cloud provider by itself.
    aiProvider: Literal["ollama", "openai", "groq", "openrouter"] | None = None


class CreateChatRequest(BaseModel):
    agentType: Literal["finance", "portfolio"] = "finance"


class CreateProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    displayName: str
    pin: str
    # The Cloudflare Turnstile response; required only when TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY are set.
    turnstileToken: str | None = Field(default=None, max_length=2048)


class SignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    userId: str
    pin: str


class ConfirmPinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pin: str


class CasUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(max_length=100)
    # Base64 of a PDF up to cas.MAX_PDF_BYTES (4 characters per 3 bytes).
    pdfBase64: str = Field(min_length=1, max_length=cas.MAX_PDF_BYTES * 4 // 3 + 4)


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Compare with the snapshot on or before this day; omitted: the previous saved day.
    baselineDate: str | None = Field(default=None, examples=["2026-09-01"])

    @field_validator("baselineDate")
    @classmethod
    def _valid_date(cls, value: str | None) -> str | None:
        try:
            return investigations.parse_baseline_date(value)
        except investigations.InvestigationError as exc:
            raise ValueError(str(exc)) from exc


class ClaimProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    displayName: str
    pin: str


class RecoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The profile picked in local mode; with account sign-in, the signed-in profile is used.
    userId: str | None = None
    recoveryCode: str
    newPin: str


def session_cookie_name(request: Request) -> str:
    return SECURE_COOKIE_PREFIX + SESSION_COOKIE if is_secure_request(request) else SESSION_COOKIE


def admin_cookie_name(request: Request) -> str:
    return SECURE_COOKIE_PREFIX + admin.ADMIN_COOKIE if is_secure_request(request) else admin.ADMIN_COOKIE


def session_id(request: Request) -> str | None:
    return request.cookies.get(session_cookie_name(request))


def signed_in_user_id(sid: str | None) -> str | None:
    """The profile this browser session is signed in to.

    With account sign-in, only a profile linked to an account counts: a session from the
    shared-computer picker (before the switch, or for a profile not yet claimed) reads as signed out.
    """
    user_id = users.session_user_id(sid)
    if user_id and accounts.uses_google() and not accounts.is_linked(user_id):
        return None
    return user_id


def current_user(request: Request) -> dict[str, Any] | None:
    """Return the signed-in profile with ``keys`` (unlocked if this session entered the PIN)."""
    sid = session_id(request)
    user_id = signed_in_user_id(sid)
    user = users.get_user(user_id) if user_id else None
    if user:
        user["keys"] = unlock.keys_for_session(user, sid)
    elif sid:
        unlock.forget_session(sid)  # expired or signed out: its key must not stay in memory
    return user


def history_gate(user: dict[str, Any] | None, *, needs_consent: bool = False) -> JSONResponse | None:
    """Return the error response for a route that reads the profile's history, or None if it may proceed."""
    if not user:
        return profile_required()
    if not user["keys"].is_unlocked:
        return unlock_required()
    if needs_consent and not privacy.has_current_consent(user["id"]):
        return consent_required()
    return None


def public_user(user: dict[str, Any]) -> dict[str, str]:
    return {"id": user["id"], "displayName": user["displayName"]}


def trace_header(trace: list[dict[str, Any]]) -> str:
    compact = []
    for step in trace[:12]:
        item = {key: value for key, value in step.items() if key != "result_preview" and not key.startswith("_")}
        if isinstance(item.get("arguments"), str):
            item["arguments"] = item["arguments"][:180]
        compact.append(item)
    return json.dumps(compact, ensure_ascii=True, separators=(",", ":"))


def request_origin(request: Request) -> str:
    configured = os.getenv("APP_ORIGIN", "").strip().rstrip("/")
    if configured:
        return configured
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", "localhost"))
    return f"{proto}://{host}"


def is_secure_request(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


def cookie_options(request: Request) -> dict[str, Any]:
    return {"key": session_cookie_name(request), "httponly": True, "secure": is_secure_request(request), "samesite": "lax", "path": "/", "max_age": SESSION_MAX_AGE_SECONDS}


def auth_error(message: str) -> JSONResponse:
    return JSONResponse({"error": message, "loginUrl": "/auth/indmoney/connect"}, status_code=401, headers={"Cache-Control": "no-store"})


# What a failed answer says to the user, by the agent's error code. The agent's own message can carry a provider's
# response body or exception text, so it goes only to the log and the saved run, never into the response.
CHAT_FAILURE_MESSAGES: dict[str, str] = {
    "provider_unreachable": "Could not reach the AI model. It may be offline; try again in a few minutes.",
    "provider_timeout": "The AI model took too long to reply. Try again, or ask a shorter question.",
    "provider_error": "The AI model returned an error. Try again in a moment.",
    "provider_not_configured": "The AI model is not set up on this copy of CA Mode. Ask whoever runs it to check its settings.",
    "provider_bad_response": "The AI model returned an error. Try again in a moment.",
    "empty_response": "The AI model returned no answer. Try again in a moment.",
    "context_too_small": "The AI model is not set up for answers this long. Ask whoever runs CA Mode to check its settings.",
    "request_too_large": "This conversation is too long for the model. Start a new chat and ask again.",
    "indmoney_not_connected": "Connect your INDmoney account to use Portfolio Analyzer.",
    "no_account_tool": "The model did not read your account data, so no answer was given. Try again.",
}
CHAT_FAILURE_DEFAULT = "Something went wrong while answering. Try again in a moment."
CHAT_FAILURE_INDMONEY = "Could not read your INDmoney data. Try again in a moment."


def chat_failure_message(code: str | None, details: str) -> str:
    """A plain sentence for a failed answer, never the exception text itself."""
    if code in CHAT_FAILURE_MESSAGES:
        return CHAT_FAILURE_MESSAGES[code]
    return CHAT_FAILURE_INDMONEY if "INDmoney" in details or "MCP" in details else CHAT_FAILURE_DEFAULT


def indmoney_unavailable() -> JSONResponse:
    """INDmoney did not answer a token refresh: the connection is kept, so this is not a reconnect prompt."""
    return JSONResponse(
        {"error": "INDmoney is not responding right now. Try again in a moment.", "indmoneyUnavailable": True},
        status_code=503, headers={"Retry-After": "30"},
    )


def profile_required() -> JSONResponse:
    return JSONResponse({"error": "Choose your profile to continue.", "profileRequired": True}, status_code=401)


def sign_in_required() -> JSONResponse:
    """Account sign-in: no Google account is waiting on this session to create or claim a profile."""
    return JSONResponse(
        {"error": "Sign in with Google to continue.", "signInRequired": True, "signInUrl": "/auth/google/start"},
        status_code=401,
    )


def local_mode_only() -> JSONResponse:
    """A shared-computer route (picking a profile by id) that account sign-in does not offer."""
    return JSONResponse({"error": "Not found."}, status_code=404)


def unlock_required() -> JSONResponse:
    return JSONResponse({"error": "Enter your PIN to unlock your history.", "unlockRequired": True}, status_code=403)


def consent_required() -> JSONResponse:
    return JSONResponse(
        {"error": "Review and accept how CA Mode stores your data to continue.", "consentRequired": True},
        status_code=403,
    )


def pin_error(exc: users.ProfileLockedError | None = None) -> JSONResponse:
    if exc is not None:
        return JSONResponse({"error": str(exc)}, status_code=429, headers={"Retry-After": str(exc.retry_after_seconds)})
    return JSONResponse({"error": "Incorrect PIN."}, status_code=401)


def rate_limited(request: Request, group: limits.RateGroup, profile_id: str | None = None) -> JSONResponse | None:
    """Count this request against ``group``'s limits; return the 429 response when it is over one."""
    try:
        limits.check_rate(group, ip=limits.client_ip(request), profile_id=profile_id)
    except limits.RateLimited as exc:
        return JSONResponse(
            {"error": str(exc), "rateLimited": True, "retryAfterSeconds": exc.retry_after_seconds},
            status_code=429, headers={"Retry-After": str(exc.retry_after_seconds)},
        )
    return None


def daily_limit_reached(exc: limits.DailyLimitReached) -> JSONResponse:
    retry_after = exc.retry_after_seconds(limits.local_now())
    return JSONResponse(
        {
            "error": str(exc), "dailyLimitReached": True, "limit": exc.limit,
            "resetsAt": exc.resets_at.isoformat(timespec="minutes"), "retryAfterSeconds": retry_after,
            "pricingUrl": public_pages.PRICING_PATH,
        },
        status_code=429, headers={"Retry-After": str(retry_after)},
    )


def credits_exhausted(exc: credits.CreditsExhausted) -> JSONResponse:
    """402: the month's credits and any top-ups are used up; the chat links to the plans for a top-up."""
    return JSONResponse(
        {
            "error": str(exc), "creditsExhausted": True, "renewsOn": exc.renews_on.isoformat(),
            "pricingUrl": public_pages.PRICING_PATH,
        },
        status_code=402,
    )


def is_indmoney_auth_error(error: Exception) -> bool:
    """Whether INDmoney rejected the token, so the chat refreshes it and tries once more.

    The agent marks these errors (``AgentRunError.auth_failed``) from ``McpAuthError``; matching the text instead
    missed some INDmoney 401s and could mistake an AI provider's 401 for an INDmoney one.
    """
    return bool(getattr(error, "auth_failed", False)) or isinstance(error, McpAuthError)


def is_same_origin(request: Request) -> bool:
    """Whether a browser sent this request from the app's own pages.

    ``Origin`` is checked against ``APP_ORIGIN`` and the address the request came to; without it, the
    browser's ``Sec-Fetch-Site`` must not say another site. A request with neither (curl, the tests) is not
    from a browser page, so it carries no visitor's cookie by surprise and passes.
    """
    origin = request.headers.get("origin")
    if origin is not None:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
        own = f"{proto}://{request.headers.get('host', '')}"
        return origin.rstrip("/") in {request_origin(request), own}
    return request.headers.get("sec-fetch-site", "same-origin") in {"same-origin", "none"}


@app.middleware("http")
async def no_store_api(request: Request, call_next):
    response = await call_next(request)
    # A route that sets its own policy (cached logos) keeps it; every other API answer is never cached.
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Refuse a write sent from another site's page (CSRF): SameSite=Lax still allows a sibling host's form."""
    if request.method in UNSAFE_METHODS and not is_same_origin(request):
        logger.warning("cross_site_request_refused", extra={"path": request.url.path})
        return JSONResponse({"error": "This request came from another site, so it was refused."}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    headers = response.headers
    headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if is_secure_request(request):
        headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


class BodySizeLimit:
    """Refuse a request body over ``MAX_BODY_BYTES`` (``MAX_CAS_BODY_BYTES`` for a statement upload) with 413.

    Checked on ``Content-Length`` before anything is read, and again while the body streams in, so a chunked
    body without a length cannot get past it either: the app then sees the client disconnect, and whatever it
    answers is replaced by the 413.
    """

    def __init__(self, app_: Any) -> None:
        self.app = app_

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = MAX_CAS_BODY_BYTES if scope["path"] == "/api/cas" else MAX_BODY_BYTES
        length = dict(scope["headers"]).get(b"content-length", b"")
        if length.isdigit() and int(length) > limit:
            await self._too_large(scope, receive, send)
            return
        received = 0
        too_large = False

        async def limited_receive() -> dict[str, Any]:
            nonlocal received, too_large
            if too_large:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    too_large = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: dict[str, Any]) -> None:
            if not too_large:
                await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            if not too_large:
                raise
        if too_large:
            await self._too_large(scope, receive, send)

    @staticmethod
    async def _too_large(scope: dict[str, Any], receive: Any, send: Any) -> None:
        response = JSONResponse({"error": "This request is too large."}, status_code=413)
        await response(scope, receive, send)


app.add_middleware(BodySizeLimit)


@app.get("/healthz")
async def healthz():
    """Liveness: the process serves requests. deploy/update.sh rolls back on this, never on /readyz."""
    return {"ok": True}


READY_TIMEOUT_SECONDS: Final = 3


def _database_ready() -> None:
    with connect_db() as connection:
        connection.execute("SELECT 1 FROM users LIMIT 1").fetchall()


async def _ollama_ready() -> str | None:
    """None when Ollama answers ``/api/tags`` (or is not this copy's model); otherwise why not."""
    if default_provider() != "ollama":
        return None
    base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").rstrip("/").removesuffix("/v1")
    try:
        async with httpx.AsyncClient(timeout=READY_TIMEOUT_SECONDS) as client:
            response = await client.get(f"{base}/api/tags")
    except httpx.HTTPError as exc:
        return f"unreachable ({type(exc).__name__})"
    return None if response.is_success else f"HTTP {response.status_code}"


@app.get("/readyz")
async def readyz():
    """Readiness for monitoring: the database answers a query and Ollama answers within a few seconds.

    503 when either fails. A sleeping Mac makes this 503 while the site still works without answers, so
    alert on it, but never restart or roll back on it (that is /healthz).
    """
    checks: dict[str, str] = {}
    try:
        await asyncio.wait_for(asyncio.to_thread(_database_ready), timeout=READY_TIMEOUT_SECONDS)
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001 - any failure means not ready; the type is enough to report
        checks["database"] = f"failed ({type(exc).__name__})"
    model_problem = await _ollama_ready()
    checks["model"] = model_problem or "ok"
    ready = all(value == "ok" for value in checks.values())
    if not ready:
        logger.warning("not_ready", extra=checks)
    return JSONResponse({"ok": ready, "checks": checks}, status_code=200 if ready else 503,
                        headers={"Cache-Control": "no-store"})


@app.get("/api/providers")
async def list_ai_providers():
    return {"providers": configured_providers(), "defaultProvider": default_provider()}


# ── Session and profiles ───────────────────────────────────────────────────────

@app.get("/api/session")
async def local_session(request: Request):
    # A visit without a stored session gets no row and no cookie: one is made on sign-in or Google start.
    sid = session_id(request)
    if sid and not touch_session(sid):
        unlock.forget_session(sid)
        sid = None
    user_id = signed_in_user_id(sid)
    user = users.get_user(user_id) if user_id else None
    locked = bool(user) and not unlock.keys_for_session(user, sid).is_unlocked
    connected = False
    if user:
        chats.purge_expired(user["id"])
        try:
            connected = bool(await users.user_access_token(user["id"]))
        except users.IndmoneyUnavailable:
            connected = True  # stored and not refused; INDmoney just did not answer the refresh
    google = accounts.uses_google()
    response = JSONResponse({
        "connected": connected,
        "user": public_user(user) if user else None,
        "locked": locked,
        "consentRequired": bool(user) and not privacy.has_current_consent(user["id"]),
        "storageMode": user["storageMode"] if user else None,
        "usage": plans.usage(user, now=limits.local_now()) if user else None,
        # The shared-computer picker only: with account sign-in nobody sees other profiles.
        "profiles": [] if google else users.list_profiles(),
        "authMode": accounts.auth_mode(),
        "account": _session_account(sid, user) if google else None,
        # False when an admin page runs this copy: backups (server path, every profile) are the operator's.
        "backupsInApp": backups_in_app(),
        # Only when sign-up asks for a Cloudflare Turnstile check.
        **({"turnstileSiteKey": site_key} if (site_key := limits.turnstile_site_key()) else {}),
    })
    if sid:
        response.set_cookie(value=sid, **cookie_options(request))
    return response


def _session_account(sid: str | None, user: dict[str, Any] | None) -> dict[str, Any] | None:
    """The signed-in account's email, or the Google account waiting to create or claim a profile."""
    if user:
        account = accounts.account_for_user(user["id"])
        return {"email": account["email"]} if account else None
    pending = accounts.pending_identity(get_session(sid)) if sid else None
    if pending is None:
        return None
    return {"email": pending.email, "name": pending.name, "pending": True, "canClaim": accounts.claims_allowed()}


def _pending_identity(request: Request) -> accounts.GoogleIdentity | None:
    sid = session_id(request)
    return accounts.pending_identity(get_session(sid)) if sid else None


def _unlocked_body(user: dict[str, Any], unlocked: unlock.Unlocked) -> dict[str, Any]:
    body: dict[str, Any] = {"user": public_user(user)}
    if unlocked.recovery_code:
        body["recoveryCode"] = unlocked.recovery_code
    return body


def _signed_in_response(
    request: Request, user: dict[str, Any], unlocked: unlock.Unlocked, status_code: int = 200,
) -> JSONResponse:
    old_sid = session_id(request)
    sid = users.sign_in(old_sid, user["id"])
    if old_sid:
        unlock.forget_session(old_sid)
    unlock.activate(sid, user["id"], unlocked.private_key)
    response = JSONResponse(_unlocked_body(user, unlocked), status_code=status_code)
    response.set_cookie(value=sid, **cookie_options(request))
    return response


async def turnstile_failure(token: str | None, request: Request) -> JSONResponse | None:
    """Return the error response when sign-up's Turnstile check is on and fails, else None."""
    if not limits.turnstile_site_key():
        return None
    try:
        passed = await limits.verify_turnstile(token, remote_ip=limits.client_address(request) or None)
    except limits.TurnstileUnavailable:
        return JSONResponse(
            {"error": "Could not run the sign-up check. Try again in a minute.", "turnstileFailed": True}, status_code=503,
        )
    if passed:
        return None
    return JSONResponse(
        {"error": "Complete the check that you are a person, then try again.", "turnstileFailed": True}, status_code=400,
    )


@app.post("/api/users", status_code=201)
async def create_profile(body: CreateProfileRequest, request: Request):
    """Create a profile and sign in. With account sign-in, the profile belongs to the Google account just signed in."""
    if blocked := rate_limited(request, "sign_up"):
        return blocked
    identity = None
    if accounts.uses_google() and (identity := _pending_identity(request)) is None:
        return sign_in_required()
    try:
        display_name = users.clean_display_name(body.displayName)
        users.validate_new_pin(body.pin)
        if blocked := await turnstile_failure(body.turnstileToken, request):
            return blocked
        pin_hash = await asyncio.to_thread(users.hash_pin, body.pin)
        user = users.create_user(display_name, pin_hash, unique_name=identity is None)
        if identity is not None:
            try:
                accounts.link(user["id"], identity)
            except accounts.AccountLinkError:
                users.delete_user(user["id"])
                return JSONResponse({"error": "This Google account already has a profile. Sign in again."}, status_code=409)
        unlocked = await asyncio.to_thread(unlock.create_keys, user["id"], body.pin)
    except users.DuplicateProfileError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except users.ProfileError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    logger.info("profile_created", extra={"user_id": user["id"], "account": bool(identity)})
    return _signed_in_response(request, user, unlocked, status_code=201)


CLAIM_FAILED = "No unclaimed profile matches that name and PIN."


@app.post("/api/account/claim")
async def claim_profile(body: ClaimProfileRequest, request: Request):
    """Link the Google account just signed in to a profile made on the shared-computer picker, proven by its PIN.

    Unknown names, profiles already claimed and wrong PINs all get the same answer, in about the same time,
    so a claim does not reveal which names exist. Wrong PINs count towards that profile's lockout.
    """
    if not accounts.uses_google():
        return local_mode_only()
    if blocked := rate_limited(request, "sign_in"):
        return blocked
    identity = _pending_identity(request)
    if identity is None:
        return sign_in_required()
    if not accounts.claims_allowed():
        return JSONResponse({"error": "Claiming existing profiles is turned off on this server."}, status_code=403)
    try:
        user = accounts.unclaimed_profile_named(users.clean_display_name(body.displayName))
    except users.ProfileError:
        user = None
    if user is None:
        await asyncio.to_thread(accounts.spend_pin_check, body.pin)
        return JSONResponse({"error": CLAIM_FAILED}, status_code=401)
    try:
        valid = await asyncio.to_thread(users.check_pin, user, body.pin)
    except users.ProfileLockedError as exc:
        return pin_error(exc)
    if not valid:
        logger.warning("profile_claim_failed", extra={"user_id": user["id"]})
        return JSONResponse({"error": CLAIM_FAILED}, status_code=401)
    try:
        accounts.link(user["id"], identity)
    except accounts.AccountLinkError:
        return JSONResponse({"error": "This Google account already has a profile. Sign in again."}, status_code=409)
    logger.info("profile_claimed", extra={"user_id": user["id"]})
    unlocked = await asyncio.to_thread(unlock.unlock_with_pin, user, body.pin)
    return _signed_in_response(request, user, unlocked)


@app.post("/api/session/login")
async def sign_in(body: SignInRequest, request: Request):
    """Shared-computer picker: sign in to the chosen profile with its PIN."""
    if accounts.uses_google():
        return local_mode_only()
    user = users.get_user(body.userId)
    if blocked := rate_limited(request, "sign_in", user["id"] if user else None):
        return blocked
    if user is None:
        return JSONResponse({"error": "Incorrect profile or PIN."}, status_code=401)
    try:
        valid = await asyncio.to_thread(users.check_pin, user, body.pin)
    except users.ProfileLockedError as exc:
        return JSONResponse(
            {"error": str(exc), "retryAfterSeconds": exc.retry_after_seconds},
            status_code=429, headers={"Retry-After": str(exc.retry_after_seconds)},
        )
    if not valid:
        return JSONResponse({"error": "Incorrect profile or PIN."}, status_code=401)
    logger.info("profile_signed_in", extra={"user_id": user["id"]})
    unlocked = await asyncio.to_thread(unlock.unlock_with_pin, user, body.pin)
    return _signed_in_response(request, user, unlocked)


@app.post("/api/session/unlock")
async def unlock_session(body: ConfirmPinRequest, request: Request):
    """Unlock the signed-in profile's history after a restart."""
    user = current_user(request)
    if not user:
        return profile_required()
    if blocked := rate_limited(request, "sign_in", user["id"]):
        return blocked
    try:
        valid = await asyncio.to_thread(users.check_pin, user, body.pin)
    except users.ProfileLockedError as exc:
        return pin_error(exc)
    if not valid:
        return pin_error()
    unlocked = await asyncio.to_thread(unlock.unlock_with_pin, user, body.pin)
    unlock.activate(session_id(request), user["id"], unlocked.private_key)
    return _unlocked_body(user, unlocked)


@app.post("/api/session/recover")
async def recover_profile(body: RecoverRequest, request: Request):
    """Set a new PIN with the recovery code, sign in, and return a replacement recovery code."""
    if accounts.uses_google():
        # Only the profile this Google account signed in to; its PIN is what is being reset.
        user = current_user(request)
        if user is None:
            return sign_in_required()
        if body.userId not in (None, user["id"]):
            return JSONResponse({"error": "Incorrect profile or recovery code."}, status_code=401)
    else:
        user = users.get_user(body.userId) if body.userId else None
    if blocked := rate_limited(request, "sign_in", user["id"] if user else None):
        return blocked
    if user is None:
        return JSONResponse({"error": "Incorrect profile or recovery code."}, status_code=401)
    try:
        unlocked = await asyncio.to_thread(unlock.recover, user["id"], body.recoveryCode, body.newPin)
    except users.ProfileLockedError as exc:
        return pin_error(exc)
    except sealing.WrongSecretError:
        return JSONResponse({"error": "Incorrect profile or recovery code."}, status_code=401)
    except users.ProfileError as exc:  # Includes NoRecoveryCodeError and an unacceptable new PIN.
        return JSONResponse({"error": str(exc)}, status_code=400)
    # Whoever knew the old PIN may still hold a signed-in, unlocked session: end them all, this one included
    # (it is replaced by a fresh session below).
    ended = unlock.end_all_sessions(user["id"])
    logger.info("profile_recovered", extra={"user_id": user["id"], "sessions_ended": ended})
    return _signed_in_response(request, user, unlocked)


@app.post("/api/session/logout")
async def sign_out(request: Request):
    sid = session_id(request)
    user_id = signed_in_user_id(sid)
    if sid:
        users.sign_out(sid)
        unlock.forget_session(sid)
    if user_id:
        chats.forget_private_chats(user_id)
    return {"user": None}


# ── Google sign-in (AUTH_MODE=google) ──────────────────────────────────────────

def _home(request: Request, query: str = "") -> RedirectResponse:
    return RedirectResponse(request_origin(request) + "/" + query, status_code=302, headers={"Cache-Control": "no-store"})


@app.get("/auth/google/start")
async def start_google_sign_in(request: Request):
    if not accounts.uses_google():
        raise HTTPException(404)
    url, values = accounts.start_sign_in(request_origin(request))
    sid = session_id(request)
    if users.session_user_id(sid) is None:
        # Not signed in: a fresh session id carries the sign-in, so no id seen before it is trusted after.
        sid = users.start_unbound_session(sid, values)
    else:
        save_session(sid, values)
    response = RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})
    response.set_cookie(value=sid, **cookie_options(request))
    return response


@app.get("/auth/google/callback")
async def finish_google_sign_in(request: Request):
    """Sign in to the profile linked to this Google account, or hold the account until it creates or claims one.

    The session id rotates either way. A linked profile's history stays locked until its PIN is entered.
    """
    admin_sid = request.cookies.get(admin_cookie_name(request))
    if admin.is_enabled() and admin.is_signing_in(admin_sid, request.query_params.get("state", "")):
        return await finish_admin_sign_in(request, admin_sid)
    if not accounts.uses_google():
        raise HTTPException(404)
    sid = session_id(request)
    stored = get_session(sid).get(accounts.SIGN_IN_KEY) if sid else None
    try:
        identity = await accounts.finish_sign_in(stored, dict(request.query_params))
    except accounts.SignInError as exc:
        logger.warning("google_sign_in_failed: %s", exc)
        if sid:
            save_session(sid, {})
        return _home(request, f"?signInError={exc.code}")
    if sid:
        unlock.forget_session(sid)
    if user_id := accounts.user_for_identity(identity):
        new_sid = users.sign_in(sid, user_id)
        logger.info("account_signed_in", extra={"user_id": user_id})
    else:
        new_sid = users.start_unbound_session(sid, accounts.pending_values(identity))
        logger.info("account_without_profile_signed_in")
    response = _home(request)
    response.set_cookie(value=new_sid, **cookie_options(request))
    return response


@app.get("/api/profile")
async def get_profile(request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return {
        "displayName": user["displayName"], "profile": users.profile_fields(user, user["keys"]),
        "updatedAt": users.profile_updated_at(user, user["keys"]),
    }


@app.put("/api/profile")
async def put_profile(body: ProfileFields, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    profile = users.update_profile(user["id"], body, user["keys"])
    updated = users.get_user(user["id"]) or user
    return {"displayName": user["displayName"], "profile": profile, "updatedAt": users.profile_updated_at(updated, user["keys"])}


# ── Goals, decisions and saved context ────────────────────────────────────────

class GoalPlanRequest(BaseModel):
    """A goal's planning inputs (saved or still being edited) and, optionally, the returns to compare."""

    model_config = ConfigDict(extra="forbid")

    currency: memory.Currency
    targetAmount: int = Field(ge=1, le=100_000_000_000)
    # Exactly one of the date and the horizon (years from today) is given.
    targetDate: date | None = None
    horizonYears: int | None = Field(default=None, ge=1, le=memory.MAX_HORIZON_YEARS)
    savedAmount: int = Field(default=0, ge=0, le=100_000_000_000)
    monthlyContribution: int = Field(default=0, ge=0, le=1_000_000_000)
    assumedReturnPct: float | None = Field(default=None, ge=0, le=30)
    inflationPct: float | None = Field(default=None, ge=0, le=15)
    flexibility: memory.Flexibility | None = None
    liquidityNeed: memory.Level | None = None
    riskTolerance: memory.Level | None = None
    lossCapacity: memory.Level | None = None
    # Yearly returns to compare instead of the default scenarios (no growth and the assumption ± 2 points).
    annualReturnPcts: list[float] | None = Field(default=None, min_length=1, max_length=goal_planning.MAX_SCENARIOS)
    # The saved goal being edited: its assigned holdings count toward the preview, as they do on the saved goal.
    goalId: str | None = Field(default=None, pattern=memory.ID_PATTERN)

    @model_validator(mode="after")
    def _one_date(self) -> "GoalPlanRequest":
        if (self.targetDate is None) == (self.horizonYears is None):
            raise ValueError("Give a target date or a horizon, not both and not neither.")
        return self


def _today() -> date:
    return snapshots.local_now().date()


def _not_found(what: str) -> JSONResponse:
    return JSONResponse({"error": f"{what} not found."}, status_code=404)


@app.get("/api/goals")
async def list_goals(request: Request):
    """The profile's goals, each with its plan, suitability and assigned holdings calculated today."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return await asyncio.to_thread(goal_portfolio.goals_overview, user, _today())


@app.post("/api/goals", status_code=201)
async def create_goal(body: memory.GoalInput, request: Request):
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    today = _today()
    try:
        goal = memory.create_goal(user["id"], body, user["keys"], today=today)
    except memory.LimitReachedError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except memory.InvalidGoalError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    view = await asyncio.to_thread(goal_portfolio.goal_with_mapping, user, goal, today)
    return JSONResponse(view, status_code=201, headers={"Location": f"/api/goals/{goal['id']}"})


@app.post("/api/goals/plan")
async def plan_goal(body: GoalPlanRequest, request: Request):
    """Calculate a plan without saving anything, for the goal editor's preview and what-if returns."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    today = _today()
    inputs = body.model_dump(mode="json", exclude={"annualReturnPcts", "horizonYears", "goalId"})
    if body.horizonYears is not None:
        inputs["targetDate"] = goal_planning.date_after_years(today, body.horizonYears).isoformat()
    mapped = None
    if body.goalId is not None:
        if memory.get_goal(user["id"], body.goalId, user["keys"]) is None:
            return _not_found("Goal")
        # Rupee holdings count only toward a rupee goal, as on the saved goal; amounts are never converted.
        if body.currency == "INR":
            mapped = await asyncio.to_thread(goal_portfolio.counted_value, user, body.goalId)
    try:
        plan = goal_planning.plan_goal(inputs, today, return_rates=body.annualReturnPcts, mapped_amount=mapped)
    except goal_planning.PlanningError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    suitability = goal_suitability.evaluate(inputs, today)
    if warning := goal_suitability.assumption_warning(inputs.get("assumedReturnPct"), suitability):
        plan = {**plan, "warnings": [*plan["warnings"], warning]}
    return {**plan, "suitability": suitability, "followUps": goal_planning.follow_ups(inputs, today)}


# Declared before /api/goals/{goal_id}, which would otherwise take "allocations" as an id.
@app.get("/api/goals/allocations")
async def get_goal_allocations(request: Request):
    """Every holding in the latest snapshot with how it is split across goals, and what is still unassigned."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return await asyncio.to_thread(goal_portfolio.allocations_view, user)


@app.put("/api/goals/allocations")
async def put_goal_allocation(body: memory.AllocationInput, request: Request):
    """Replace how one holding is split across goals. Bookkeeping only: nothing is bought or sold."""
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    try:
        return await asyncio.to_thread(goal_portfolio.assign, user, body)
    except goal_portfolio.NoSnapshotError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except memory.LimitReachedError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except (goal_portfolio.UnknownHoldingError, memory.UnknownGoalError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)


@app.get("/api/goals/{goal_id}")
async def get_goal(goal_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    goal = memory.get_goal(user["id"], goal_id, user["keys"])
    if goal is None:
        return _not_found("Goal")
    return await asyncio.to_thread(goal_portfolio.goal_with_mapping, user, goal, _today())


@app.get("/api/goals/{goal_id}/funds")
async def goal_funds(goal_id: str, request: Request, category: str | None = None):
    """INDmoney's figures for funds in the categories that suit a goal, each with its source and date.

    Fetched live (cached in memory, never stored); listed by name, never ranked. ``category`` limits it to one
    ``goal_suitability.CATEGORIES`` id. Not advice.
    """
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    goal = memory.get_goal(user["id"], goal_id, user["keys"])
    if goal is None:
        return _not_found("Goal")
    try:
        return await fund_data.goal_comparison(user, goal, _today(), category)
    except fund_data.FundDataError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)


@app.put("/api/goals/{goal_id}")
async def update_goal(goal_id: str, body: memory.GoalInput, request: Request):
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    today = _today()
    try:
        goal = memory.update_goal(user["id"], goal_id, body, user["keys"], today=today)
    except memory.InvalidGoalError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    if goal is None:
        return _not_found("Goal")
    return await asyncio.to_thread(goal_portfolio.goal_with_mapping, user, goal, today)


@app.delete("/api/goals/{goal_id}")
async def delete_goal(goal_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return {"deleted": True} if memory.delete_goal(user["id"], goal_id, user["keys"]) else _not_found("Goal")


@app.get("/api/decisions")
async def list_decisions(request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return {"maxDecisions": memory.MAX_DECISIONS, "decisions": memory.list_decisions(user["id"], user["keys"])}


@app.post("/api/decisions", status_code=201)
async def create_decision(body: memory.DecisionInput, request: Request):
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    try:
        decision = memory.create_decision(user["id"], body, user["keys"])
    except memory.LimitReachedError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except memory.UnknownGoalError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    return JSONResponse(decision, status_code=201, headers={"Location": f"/api/decisions/{decision['id']}"})


@app.put("/api/decisions/{decision_id}")
async def update_decision(decision_id: str, body: memory.DecisionInput, request: Request):
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    try:
        decision = memory.update_decision(user["id"], decision_id, body, user["keys"])
    except memory.UnknownGoalError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    return decision or _not_found("Decision")


@app.delete("/api/decisions/{decision_id}")
async def delete_decision(decision_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return {"deleted": True} if memory.delete_decision(user["id"], decision_id) else _not_found("Decision")


@app.get("/api/context")
async def get_saved_context(request: Request):
    """Everything the assistant may draw on, grouped by where it came from."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    keys = user["keys"]
    return {
        "confirmed": {
            "preferences": {
                "fields": users.profile_fields(user, keys), "updatedAt": users.profile_updated_at(user, keys),
                "source": memory.SOURCE_USER,
            },
            "goals": memory.list_goals(user["id"], keys),
            "decisions": memory.list_decisions(user["id"], keys),
        },
        "observed": observed_sources(user),
        "inferred": {
            "stored": False,
            "note": "CA Mode does not save details the assistant infers in chats. Goal projections are calculated "
                    "when needed from your saved goals and are never stored.",
        },
    }


@app.delete("/api/context")
async def clear_saved_context(request: Request):
    """Delete the profile's goals, decisions and profile details. Chats, snapshots and statements are kept."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    memory.clear_saved_context(user["id"])
    logger.info("saved_context_cleared", extra={"user_id": user["id"]})
    return {"cleared": True}


async def revoke_indmoney(user: dict[str, Any]) -> None:
    stored = user["indmoney"]
    if not (stored.get("accessToken") and stored.get("clientId") and stored.get("clientSecret")):
        return
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            await client.post(INDMONEY_REVOKE_URL, data={
                "token": stored["accessToken"], "token_type_hint": "access_token",
                "client_id": stored["clientId"], "client_secret": stored["clientSecret"],
            })
    except Exception:
        logger.exception("INDmoney token revocation failed")


@app.delete("/api/users/me")
async def delete_profile(body: ConfirmPinRequest, request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    try:
        valid = await asyncio.to_thread(users.check_pin, user, body.pin)
    except users.ProfileLockedError as exc:
        return pin_error(exc)
    if not valid:
        return pin_error()
    await remove_profile(user)
    logger.info("profile_deleted", extra={"user_id": user["id"]})
    return {"deleted": True}


async def remove_profile(user: dict[str, Any]) -> None:
    """Revoke the profile's INDmoney token and delete it with everything it owns, its browser sessions included."""
    await revoke_indmoney(user)
    unlock.end_all_sessions(user["id"])
    users.delete_user(user["id"])


# ── Privacy: consent, storage mode, export ────────────────────────────────────

@app.get("/api/privacy")
async def get_privacy(request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    return privacy.privacy_state(user)


@app.post("/api/page-views")
async def count_page_view(body: page_views.PageViewInput, request: Request):
    """Count one anonymous view of an app page.

    ``counted`` is false when counting is off, or the profile has not accepted the current
    notice or is in private mode; nothing is stored then. No Idempotency-Key: the client sends
    each view once and never retries, and a duplicate only adds one to a daily count.
    """
    user = current_user(request)
    if not user:
        return profile_required()
    counted = page_views.is_enabled() and snapshots.snapshots_allowed(user)
    if counted:
        page_views.record(body.route, today=snapshots.local_now().date())
    return {"counted": counted}


@app.post("/api/privacy/consent")
async def accept_privacy(body: privacy.ConsentRequest, request: Request):
    """Accept the notice or change data settings. Needs the unlocked session: private mode and a shorter
    retention delete saved history, so a session cookie alone (without the PIN) must not be able to."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    try:
        privacy.record_consent(user, body)
    except privacy.StaleNoticeError as exc:
        return JSONResponse({"error": str(exc), "policyVersion": privacy.POLICY_VERSION}, status_code=409)
    snapshots.prune_snapshots(user["id"])
    logger.info("privacy_consent_recorded", extra={"user_id": user["id"], "storage_mode": body.storageMode})
    updated = users.get_user(user["id"])
    assert updated is not None  # current_user() just read this profile.
    return privacy.privacy_state(updated)


@app.post("/api/users/me/export")
async def export_profile_data(body: ConfirmPinRequest, request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    try:
        valid = await asyncio.to_thread(users.check_pin, user, body.pin)
    except users.ProfileLockedError as exc:
        return pin_error(exc)
    if not valid:
        return pin_error()
    keys = await asyncio.to_thread(unlock.keys_from_pin, user, body.pin)
    user["keys"] = keys
    logger.info("profile_data_exported", extra={"user_id": user["id"]})
    return JSONResponse(
        privacy.export_data(
            user, snapshots.all_snapshots(user["id"], keys), cas.all_statements(user["id"], keys),
            investigations.all_investigations(user["id"], keys), memory.export_context(user["id"], keys),
            agent_runs.all_runs(user["id"], keys), brokers.export_brokers(user["id"], keys),
        ),
        headers={"Content-Disposition": 'attachment; filename="ca-mode-export.json"'},
    )


@app.delete("/api/users/me/history")
async def clear_profile_history(request: Request):
    """Delete saved history. Needs the unlocked session (the PIN entered in this browser), like reading it."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    privacy.clear_history(user["id"])
    logger.info("profile_history_cleared", extra={"user_id": user["id"]})
    return {"cleared": True}


@app.post("/api/users/me/recovery-code")
async def new_recovery_code(body: ConfirmPinRequest, request: Request):
    """Replace the recovery code; the old one stops working."""
    user = current_user(request)
    if not user:
        return profile_required()
    try:
        valid = await asyncio.to_thread(users.check_pin, user, body.pin)
    except users.ProfileLockedError as exc:
        return pin_error(exc)
    if not valid:
        return pin_error()
    code = await asyncio.to_thread(unlock.replace_recovery_code, user, body.pin)
    logger.info("recovery_code_replaced", extra={"user_id": user["id"]})
    return {"recoveryCode": code}


# ── CAS statements ─────────────────────────────────────────────────────────────

@app.post("/api/cas", status_code=201)
async def upload_cas(body: CasUploadRequest, request: Request):
    """Parse a CAS PDF in memory and save only its holdings, sealed with the profile's keys."""
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    if user["storageMode"] != "device":
        return JSONResponse({"error": "Private mode saves no history. Choose to save history to upload a CAS."}, status_code=409)
    try:
        pdf = base64.b64decode(body.pdfBase64, validate=True)
    except ValueError:
        return JSONResponse({"error": "The file could not be read. Try uploading it again."}, status_code=400)
    folio_key = mf_ledger.folio_key_for(await asyncio.to_thread(mf_ledger.folio_salt, user["id"], user["keys"]))
    try:
        statement = await asyncio.to_thread(cas.parse_statement, pdf, body.password, folio_key=folio_key)
    except cas.CASError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    summary = cas.store_statement(user["id"], statement, user["keys"])
    has_ledger = bool((statement.get("ledger") or {}).get("schemes"))
    logger.info("cas_uploaded", extra={"user_id": user["id"], "source": statement["source"], "ledger": has_ledger})
    return {**summary, "ledger": {"available": has_ledger, "hint": None if has_ledger else mf_ledger.HINT}}


@app.get("/api/cas")
async def list_cas(request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return {"statements": cas.list_statements(user["id"], user["keys"])}


@app.delete("/api/cas/{statement_id}")
async def delete_cas(statement_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    if not cas.delete_statement(user["id"], statement_id):
        return JSONResponse({"error": "Statement not found."}, status_code=404)
    return {"deleted": True}


@app.get("/api/returns")
async def mutual_fund_returns(request: Request, benchmark: str = benchmarks.DEFAULT_BENCHMARK):
    """Mutual fund returns (FIFO lots, XIRR) from the detailed CAS ledger, compared with a benchmark index fund.

    Reading needs no consent, like the CAS list.
    """
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    if benchmark not in benchmarks.BENCHMARK_IDS:
        return JSONResponse({"error": "Unknown benchmark.", "benchmarks": list(benchmarks.BENCHMARK_IDS)}, status_code=422)
    today = snapshots.local_now().date()
    return await asyncio.to_thread(mf_returns.returns_for, user["id"], user["keys"], today, benchmark)


@app.get("/api/tax")
async def mutual_fund_tax(request: Request, fy: str | None = None):
    """Capital gains on mutual funds for a financial year (default: the current one), with an estimated tax and,
    for the current year, sell-planning figures. Reading needs no consent, like the returns.
    """
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    today = snapshots.local_now().date()
    if fy:
        try:
            mf_tax.parse_fy(fy, today)
        except ValueError as error:
            return JSONResponse({"error": str(error), "fys": mf_tax.fy_options(today)}, status_code=422)
    slab = users.profile_fields(user, user["keys"]).get("taxSlabPct")
    return await asyncio.to_thread(mf_tax.tax_for, user["id"], user["keys"], today, fy, slab)


# ── Backups ────────────────────────────────────────────────────────────────────

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def backups_in_app() -> bool:
    """Whether profiles may see and start backups (every profile's data, the server's path).

    Never with an admin page (the operator's job). Otherwise ``BACKUPS_IN_APP`` decides when set; unset, only a
    copy on one computer offers them: ``AUTH_MODE=local`` with no ``APP_ORIGIN`` or a localhost one.
    """
    if admin.is_enabled():
        return False
    flag = os.getenv("BACKUPS_IN_APP", "").strip().lower()
    if flag:
        return flag in {"1", "true", "yes", "on"}
    if accounts.uses_google():
        return False
    origin = os.getenv("APP_ORIGIN", "").strip()
    if not origin:
        return True
    return (urlsplit(origin).hostname or "") in _LOCAL_HOSTS


@app.get("/api/backups")
async def backup_status(request: Request):
    if not backups_in_app():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    if not current_user(request):
        return profile_required()
    return backup.status()


@app.post("/api/backups", status_code=201)
async def create_backup(request: Request):
    """Back up the whole database now (all profiles; history stays sealed with each PIN)."""
    if not backups_in_app():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    user = current_user(request)
    if not user:
        return profile_required()
    if blocked := rate_limited(request, "backup", user["id"]):
        return blocked
    try:
        path = await asyncio.to_thread(backup.create_backup)
    except backup.BackupError as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    logger.info("manual_backup_created", extra={"user_id": user["id"]})
    return {"file": path.name, **backup.status()}


# ── INDmoney OAuth ─────────────────────────────────────────────────────────────

async def register_oauth_client(redirect_uri: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Discover INDmoney's OAuth server and dynamically register this app as a client."""
    async with httpx.AsyncClient(timeout=30) as client:
        resource_response = await client.get(MCP_RESOURCE_METADATA)
        resource_response.raise_for_status()
        servers = resource_response.json().get("authorization_servers", [])
        if not servers:
            raise HTTPException(502, "INDmoney did not advertise an OAuth authorization server")
        metadata_response = await client.get(f"{servers[0].rstrip('/')}/.well-known/oauth-authorization-server")
        metadata_response.raise_for_status()
        metadata = metadata_response.json()
        registration = await client.post(metadata["registration_endpoint"], json={
            "client_name": "CA Mode", "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post",
        })
        if not registration.is_success:
            raise HTTPException(502, f"INDmoney OAuth client registration failed: HTTP {registration.status_code} {registration.text[:300]}")
        client_info = registration.json()
    if not metadata.get("authorization_endpoint"):
        raise HTTPException(502, "INDmoney did not advertise an OAuth authorization endpoint")
    return metadata, client_info


@app.get("/auth/indmoney/connect")
async def connect_indmoney(request: Request):
    sid = session_id(request)
    user_id = signed_in_user_id(sid)
    if not user_id or not privacy.has_current_consent(user_id):
        # The connection belongs to a profile that has accepted the privacy notice;
        # the app shows the profile picker or the notice.
        return RedirectResponse(request_origin(request) + "/", status_code=302, headers={"Cache-Control": "no-store"})
    if not brokers.can_connect({"id": user_id}, brokers.INDMONEY_ID):
        return broker_error_redirect(request, "limit")
    redirect_uri = f"{request_origin(request)}/auth/indmoney/callback"
    state, verifier = random_token(), random_token()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    try:
        metadata, client_info = await register_oauth_client(redirect_uri)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.warning("INDmoney OAuth discovery failed: %s", type(exc).__name__)
        raise HTTPException(502, "Could not reach INDmoney sign-in. Try again shortly.") from exc
    if not client_info.get("client_id") or not client_info.get("client_secret"):
        raise HTTPException(502, "INDmoney registration did not return the required client credentials")
    save_session(sid, {"state": state, "verifier": verifier, "clientId": client_info["client_id"], "clientSecret": client_info["client_secret"], "redirectUri": redirect_uri})
    authorize = metadata["authorization_endpoint"] + "?" + urlencode({
        "response_type": "code", "client_id": client_info["client_id"], "redirect_uri": redirect_uri,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "resource": MCP_RESOURCE, "scope": "portfolio:read market:read",
    })
    return RedirectResponse(authorize, status_code=302, headers={"Cache-Control": "no-store"})


async def refresh_snapshot_in_background(user_id: str) -> None:
    try:
        await snapshots.refresh_user(user_id, mcp_url=MCP_RESOURCE)
    except Exception:
        logger.warning("initial_snapshot_failed", extra={"user_id": user_id}, exc_info=True)


@app.get("/auth/indmoney/callback")
async def finish_indmoney_login(request: Request, background_tasks: BackgroundTasks):
    error = request.query_params.get("error_description") or request.query_params.get("error")
    if error:
        return PlainTextResponse(f"INDmoney sign-in was not completed: {error}", status_code=400)
    sid = session_id(request)
    stored = get_session(sid) if sid else {}
    user_id = signed_in_user_id(sid)
    code = request.query_params.get("code")
    if not sid or not user_id or not stored.get("state") or not stored.get("verifier") or not stored.get("clientId") or not stored.get("clientSecret") or not code or request.query_params.get("state") != stored.get("state"):
        return PlainTextResponse("INDmoney sign-in could not be verified. Please connect again.", status_code=400)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            token_response = await client.post(INDMONEY_TOKEN_URL, data={
                "grant_type": "authorization_code", "code": code,
                "redirect_uri": stored.get("redirectUri", f"{request_origin(request)}/auth/indmoney/callback"),
                "client_id": stored["clientId"], "client_secret": stored["clientSecret"],
                "code_verifier": stored["verifier"], "resource": MCP_RESOURCE,
            })
    except httpx.HTTPError as exc:
        logger.warning("INDmoney token exchange failed: %s", type(exc).__name__)
        return PlainTextResponse("Could not reach INDmoney to finish sign-in. Please connect again.", status_code=502)
    if not token_response.is_success:
        return PlainTextResponse(f"INDmoney token exchange failed: HTTP {token_response.status_code} {token_response.text[:500]}", status_code=502)
    try:
        token = token_response.json()
    except ValueError:
        token = None
    if not isinstance(token, dict) or not token.get("access_token"):
        return PlainTextResponse("INDmoney sign-in did not return an access token. Please connect again.", status_code=502)
    try:
        brokers.save_indmoney_connection(user_id, {
            "clientId": stored["clientId"], "clientSecret": stored["clientSecret"],
            "accessToken": token["access_token"], "refreshToken": token.get("refresh_token"),
            "expiresAt": users.now_ms() + int(token.get("expires_in", 3600)) * 1000,
        })
    except brokers.BrokerLimitReached:
        save_session(sid, {})
        return broker_error_redirect(request, "limit")
    save_session(sid, {})
    user = users.get_user(user_id)
    if user and snapshots.snapshots_allowed(user):
        background_tasks.add_task(refresh_snapshot_in_background, user_id)
    return RedirectResponse(request_origin(request) + "/", status_code=302, headers={"Cache-Control": "no-store"})


@app.post("/auth/indmoney/disconnect")
async def disconnect_indmoney(request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    await revoke_indmoney(user)
    users.clear_indmoney(user["id"])
    fund_data.clear_cache(user["id"])
    return {"connected": False}


# ── Broker OAuth (Zerodha, FYERS, Upstox, Dhan, Groww) ─────────────────────────────────────────

BROKER_OAUTH_KEY = "brokerOauth"


def broker_error_redirect(request: Request, broker_id: str) -> RedirectResponse:
    return RedirectResponse(f"{request_origin(request)}/?brokerError={quote(broker_id)}", status_code=302, headers={"Cache-Control": "no-store"})


@app.get("/auth/brokers/{broker_id}/connect")
async def connect_broker_oauth(broker_id: str, request: Request):
    broker = brokers.get_broker(broker_id)
    if broker is None or broker.auth != "oauth":
        raise HTTPException(404, "That broker is not available.")
    sid = session_id(request)
    user = current_user(request)
    if not user or history_gate(user, needs_consent=True):
        return RedirectResponse(request_origin(request) + "/", status_code=302, headers={"Cache-Control": "no-store"})
    if not brokers.can_connect(user, broker.id):
        return broker_error_redirect(request, "limit")
    redirect_uri = f"{request_origin(request)}/auth/brokers/{broker.id}/callback"
    state = random_token()
    verifier, challenge = broker_oauth.pkce()
    try:
        async with httpx.AsyncClient(timeout=broker_oauth.TIMEOUT_SECONDS) as client:
            metadata = await broker_oauth.discover(broker.mcp_url, client)
            client_info = await broker_oauth.register(metadata, redirect_uri, client)
        link = broker_oauth.authorize_url(metadata, client_info["clientId"], redirect_uri, state, challenge, broker.mcp_url)
    except (broker_oauth.OAuthError, httpx.HTTPError, ValueError, KeyError) as exc:
        logger.warning("broker_oauth_start_failed", extra={"broker": broker.id, "error": type(exc).__name__})
        return broker_error_redirect(request, broker.id)
    stored = get_session(sid) if sid else {}
    stored.pop("updatedAt", None)
    stored.pop("sessionExpiresAt", None)
    stored[BROKER_OAUTH_KEY] = {
        "broker": broker.id, "state": state, "verifier": verifier, "client": client_info,
        "tokenEndpoint": metadata["token_endpoint"], "redirectUri": redirect_uri,
    }
    save_session(sid, stored)
    return RedirectResponse(link, status_code=302, headers={"Cache-Control": "no-store"})


@app.get("/auth/brokers/{broker_id}/callback")
async def finish_broker_oauth(broker_id: str, request: Request):
    broker = brokers.get_broker(broker_id)
    if broker is None or broker.auth != "oauth":
        raise HTTPException(404, "That broker is not available.")
    sid = session_id(request)
    user = current_user(request)
    stored = get_session(sid) if sid else {}
    pending = stored.get(BROKER_OAUTH_KEY) if isinstance(stored.get(BROKER_OAUTH_KEY), dict) else None
    code, state = request.query_params.get("code"), request.query_params.get("state")
    if (
        not user or not pending or pending.get("broker") != broker.id or not code or not state
        or not hmac.compare_digest(str(state), str(pending.get("state")))
        or request.query_params.get("error")
    ):
        return broker_error_redirect(request, broker.id)
    stored.pop(BROKER_OAUTH_KEY, None)
    stored.pop("updatedAt", None)
    stored.pop("sessionExpiresAt", None)
    save_session(sid, stored)  # the state is single use
    try:
        async with httpx.AsyncClient(timeout=broker_oauth.TIMEOUT_SECONDS) as client:
            token = await broker_oauth.exchange_code(
                pending["tokenEndpoint"], pending["client"], code, pending["verifier"], pending["redirectUri"],
                broker.mcp_url, client,
            )
    except (broker_oauth.OAuthError, httpx.HTTPError, KeyError) as exc:
        logger.warning("broker_oauth_exchange_failed", extra={"broker": broker.id, "error": type(exc).__name__})
        return broker_error_redirect(request, broker.id)
    expires_in = broker_oauth.expires_in_seconds(token)
    try:
        brokers.save_oauth(user["id"], broker.id, {
            "accessToken": token["access_token"], "refreshToken": token.get("refresh_token"),
            "expiresAt": users.now_ms() + expires_in * 1000, "client": pending["client"], "tokenEndpoint": pending["tokenEndpoint"],
        })
    except brokers.BrokerLimitReached:
        return broker_error_redirect(request, "limit")
    return RedirectResponse(f"{request_origin(request)}/#/holdings/{broker.id}", status_code=302, headers={"Cache-Control": "no-store"})


# ── Broker connections ─────────────────────────────────────────────────────────

def unknown_broker() -> JSONResponse:
    return JSONResponse({"error": "That broker is not available."}, status_code=404)


@app.get("/api/brokers")
async def list_brokers(request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    return {"brokers": brokers.broker_list(user["id"]), "limit": brokers.broker_limit(user["id"]),
            "connected": brokers.connected_count(user["id"])}


def broker_limit_response(user: dict[str, Any]) -> JSONResponse:
    return JSONResponse(brokers.limit_error(user["id"]), status_code=403)


@app.post("/api/brokers/{broker_id}/connect")
async def connect_broker(broker_id: str, request: Request):
    """Start a broker login: returns the broker's own login link for the user to open."""
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    broker = brokers.get_broker(broker_id)
    if broker is None:
        return unknown_broker()
    if not brokers.can_connect(user, broker.id):
        return broker_limit_response(user)
    if broker.auth == "oauth":
        return {"broker": broker.id, "name": broker.name, "status": "disconnected", "auth": broker.auth,
                "authorizeUrl": f"/auth/brokers/{broker.id}/connect"}
    ucc = None
    if broker.auth == "mcp_login_qr":
        try:
            body = await request.json()
        except ValueError:
            body = None
        ucc = body.get("ucc") if isinstance(body, dict) else None
        if not isinstance(ucc, str) or not brokers.UCC_RE.match(ucc):
            return JSONResponse({"error": "Enter your 5-character client code (UCC)."}, status_code=422)
    if blocked := rate_limited(request, "broker", user["id"]):
        return blocked
    try:
        started = await brokers.start_login(user["id"], broker, ucc=ucc)
    except brokers.BrokerLimitReached:
        return broker_limit_response(user)
    except brokers.BrokerError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    except Exception as exc:
        logger.warning("broker_connect_failed", extra={"broker": broker.id, "error": type(exc).__name__})
        return JSONResponse({"error": f"Could not reach {broker.name}. Try again in a moment."}, status_code=502)
    return started


@app.post("/api/brokers/{broker_id}/verify")
async def verify_broker(broker_id: str, request: Request):
    """Kotak: the user scanned the QR code in the Neo app; ask Kotak to validate the login."""
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    broker = brokers.get_broker(broker_id)
    if broker is None:
        return unknown_broker()
    if blocked := rate_limited(request, "broker", user["id"]):
        return blocked
    try:
        return await brokers.verify_login(user["id"], broker)
    except brokers.BrokerError as exc:
        return JSONResponse({"error": str(exc), "status": "pending"}, status_code=409)


@app.get("/api/brokers/{broker_id}/status")
async def broker_status(broker_id: str, request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    if not privacy.has_current_consent(user["id"]):
        return consent_required()
    broker = brokers.get_broker(broker_id)
    if broker is None:
        return unknown_broker()
    if blocked := rate_limited(request, "broker", user["id"]):
        return blocked
    return await brokers.check_status(user["id"], broker)


async def indmoney_tool_list(user: dict[str, Any], request: Request) -> Any:
    """INDmoney's MCP tools in the brokers' shape; ``read`` only for the read-only allowlist."""
    if blocked := rate_limited(request, "broker", user["id"]):
        return blocked
    name = {"broker": brokers.INDMONEY_ID, "name": "INDmoney"}
    try:
        token = await users.user_access_token(user["id"])
    except users.IndmoneyUnavailable:
        return indmoney_unavailable()
    if not token:
        return {**name, "tools": [], "needsConnection": True}
    try:
        return {**name, "tools": await brokers.indmoney_tools(user["id"], token)}
    except Exception as exc:
        logger.warning("broker_tools_failed", extra={"broker": brokers.INDMONEY_ID, "error": type(exc).__name__})
        return JSONResponse({"error": "Could not read INDmoney's tool list right now. Try again in a moment."}, status_code=502)


@app.get("/api/brokers/{broker_id}/tools")
async def broker_tools_list(broker_id: str, request: Request):
    """The tools the broker's MCP server exposes, and which of them CA Mode may call (read-only)."""
    user = current_user(request)
    if not user:
        return profile_required()
    if broker_id == brokers.INDMONEY_ID:
        return await indmoney_tool_list(user, request)
    broker = brokers.get_broker(broker_id)
    if broker is None:
        return unknown_broker()
    if blocked := rate_limited(request, "broker", user["id"]):
        return blocked
    try:
        return await brokers.list_tools(broker, user_id=user["id"])
    except brokers.BrokerError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)


@app.post("/api/brokers/{broker_id}/disconnect")
async def disconnect_broker(broker_id: str, request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    if brokers.get_broker(broker_id) is None:
        return unknown_broker()
    brokers.delete_connection(user["id"], broker_id)
    return {"connected": False}


async def broker_holdings_payloads(user: dict[str, Any], *, refresh: bool, only: str | None = None) -> list[dict[str, Any]]:
    """Each connected broker's holdings: live when ``refresh`` and the session works, else the stored copy."""
    store = snapshots.snapshots_allowed(user)
    found = [item for item in brokers.connections(user["id"]) if only in (None, item["broker"])]
    payloads = await asyncio.gather(*(
        brokers.fetch_holdings(
            user["id"], user["keys"], brokers.BROKERS[item["broker"]], live=refresh, store=store, with_logos=True,
        )
        for item in found
    ))
    return list(payloads)


@app.get("/api/brokers/{broker_id}/holdings")
async def broker_holdings(broker_id: str, request: Request, refresh: bool = False):
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    broker = brokers.get_broker(broker_id)
    if broker is None:
        return unknown_broker()
    if refresh and (blocked := rate_limited(request, "broker", user["id"])):
        return blocked
    if not brokers.has_connection(user["id"]):
        return {"available": False, "broker": broker.id, "name": broker.name, "status": "disconnected"}
    # A page load shows the last copy; "refresh" asks the broker, which needs a live login.
    payloads = await broker_holdings_payloads(user, refresh=refresh, only=broker.id)
    if not payloads:
        return {"available": False, "broker": broker.id, "name": broker.name, "status": "disconnected"}
    return brokers.public(payloads[0])


@app.get("/api/holdings/combined")
async def combined_holdings(request: Request, refresh: bool = False):
    """INDmoney's latest snapshot and every connected broker side by side, with one deduplicated total."""
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    if refresh and (blocked := rate_limited(request, "broker", user["id"])):
        return blocked
    snapshot = await asyncio.to_thread(snapshots.latest_snapshot, user["id"], keys=user["keys"])
    payloads = await broker_holdings_payloads(user, refresh=refresh)
    return await asyncio.to_thread(brokers.combined, snapshot, payloads, logo_user=user["id"])


# ── Portfolio snapshots ────────────────────────────────────────────────────────

def _snapshot_summary(snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    if not snapshot:
        return None
    return {
        "asOfDate": snapshot["asOfDate"], "capturedAt": snapshot["capturedAt"],
        "networthInr": snapshot["networthInr"], "unavailable": snapshot.get("errors", {}),
    }


def _snapshot_history(user: dict[str, Any], days: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None]:
    history = snapshots.networth_history(user["id"], days, keys=user["keys"])
    combined = broker_history.with_combined(user["id"], history, days, keys=user["keys"])
    return history, combined, snapshots.latest_snapshot(user["id"], keys=user["keys"])


@app.get("/api/snapshots")
async def list_snapshots(request: Request, days: int = Query(default=30, ge=1, le=365)):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    # Up to a year of sealed snapshots, each opened and parsed: off the event loop, so other requests carry on.
    history, combined, latest = await asyncio.to_thread(_snapshot_history, user, days)
    has_combined = combined is not history
    return {
        "latest": _snapshot_summary(latest),
        "history": [
            {"date": point["date"], "networthInr": point["networthInr"],
             **({"combinedInr": point["combinedInr"], "combined": point["combined"]} if has_combined else {})}
            for point in combined
        ],
        "includesBrokers": has_combined,
        "schedule": f"{snapshots.SNAPSHOT_TIME:%H:%M} {snapshots.SNAPSHOT_TIMEZONE_NAME}",
    }


_LOGO_TYPES: Final = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}


@app.get("/api/logos/{key}")
async def logo_file(key: str, request: Request, s: str = ""):
    """A cached company or fund-house logo. Only serves files already downloaded; never fetches.

    ``s`` must be the signed-in profile's signature for the key (``logos.with_logos``); a missing or
    wrong one gets the same 404 as an uncached key, so no profile can probe what another one holds.
    """
    user = current_user(request)
    if not user:
        return profile_required()
    allowed = logos.valid_key(key) and logos.signature_ok(user["id"], key, s)
    path = logos.cached_path(key) if allowed else None
    media_type = _LOGO_TYPES.get(path.suffix.lower()) if path else None
    if path is None or media_type is None:
        return JSONResponse({"error": "No logo for that key."}, status_code=404)
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=604800"})


@app.get("/api/portfolio")
async def portfolio_figures(request: Request):
    """Computed figures and every holding from the latest snapshot, for the overview pages."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    snapshot = await asyncio.to_thread(snapshots.latest_snapshot, user["id"], keys=user["keys"])
    if not snapshot:
        return {"available": False}
    figures = await asyncio.to_thread(snapshots.portfolio_figures, snapshot, user["id"])
    return {"available": True, **_snapshot_summary(snapshot), **figures}


@app.post("/api/snapshots/refresh")
async def refresh_snapshot(request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    if not privacy.has_current_consent(user["id"]):
        return consent_required()
    if user["storageMode"] != "device":
        return JSONResponse({"error": "Private mode keeps no snapshots. Choose to save history to turn them on."}, status_code=409)
    try:
        token = await users.user_access_token(user["id"])
    except users.IndmoneyUnavailable:
        return indmoney_unavailable()
    if not token:
        return auth_error("Connect your INDmoney account to save portfolio snapshots.")
    try:
        snapshot = await snapshots.refresh_user(user["id"], mcp_url=MCP_RESOURCE)
    except snapshots.SnapshotError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    except Exception as exc:
        logger.warning("manual_snapshot_failed", extra={"user_id": user["id"]}, exc_info=True)
        return JSONResponse({"error": "Could not save a snapshot from INDmoney. Try again in a moment."}, status_code=502)
    return {"latest": _snapshot_summary(snapshot)}


# ── Investigations ─────────────────────────────────────────────────────────────

@app.post("/api/investigations", status_code=201)
async def create_investigation(body: InvestigationRequest, request: Request):
    """Compare the latest saved snapshot with an earlier one, check the data, and save the result.

    Reads only saved snapshots (never INDmoney), so repeating the request has no side
    effect beyond another saved run; no idempotency key is needed.
    """
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    if blocked := rate_limited(request, "investigation", user["id"]):
        return blocked
    try:
        record = await investigations.investigate_portfolio_change(user, baseline_date=body.baselineDate, trigger="api")
    except investigations.InvestigationStorageError as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)
    logger.info("investigation_run", extra={"user_id": user["id"], "status": record["status"]})
    if not record["saved"]:
        # Private mode, or the result could not be saved: nothing was created.
        return JSONResponse(record, status_code=200)
    return JSONResponse(record, status_code=201, headers={"Location": f"/api/investigations/{record['id']}"})


@app.get("/api/investigations")
async def list_investigations(request: Request, limit: int = Query(default=20, ge=1, le=investigations.KEEP_INVESTIGATIONS)):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return {"investigations": investigations.list_investigations(user["id"], user["keys"], limit=limit)}


@app.get("/api/investigations/{investigation_id}")
async def get_investigation(investigation_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    record = investigations.get_investigation(user["id"], investigation_id, user["keys"])
    if record is None:
        return JSONResponse({"error": "Investigation not found."}, status_code=404)
    return record


@app.delete("/api/investigations/{investigation_id}")
async def delete_investigation(investigation_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    if not investigations.delete_investigation(user["id"], investigation_id):
        return JSONResponse({"error": "Investigation not found."}, status_code=404)
    return {"deleted": True}


# ── Answer runs ────────────────────────────────────────────────────────────────

@app.get("/api/runs")
async def list_agent_runs(request: Request, limit: int = Query(default=50, ge=1, le=agent_runs.KEEP_RUNS)):
    """Saved answer runs, newest first: the question's start, task, verdict, outcome and counts."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return {"runs": agent_runs.list_runs(user["id"], user["keys"], limit=limit)}


@app.get("/api/runs/{run_id}")
async def get_agent_run(run_id: str, request: Request):
    """One saved answer run with its recorded events."""
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    record = agent_runs.get_run(user["id"], run_id, user["keys"])
    return record if record is not None else _not_found("Answer run")


@app.delete("/api/runs/{run_id}")
async def delete_agent_run(run_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    if not agent_runs.delete_run(user["id"], run_id):
        return _not_found("Answer run")
    return {"deleted": True}


# ── Chats ──────────────────────────────────────────────────────────────────────

@app.get("/api/chats")
async def list_chats(request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    return {"chats": chats.list_chats(user)}


@app.post("/api/chats", status_code=201)
async def create_chat(request: Request, body: CreateChatRequest):
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    return chats.create_chat(user, body.agentType)


@app.get("/api/chats/{chat_id}")
async def get_chat(chat_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    chat = chats.read_chat(user, chat_id)
    if chat is None:
        return JSONResponse({"error": "Chat not found."}, status_code=404)
    return chat


@app.delete("/api/chats/{chat_id}")
async def delete_chat(chat_id: str, request: Request):
    user = current_user(request)
    if blocked := history_gate(user):
        return blocked
    if not chats.delete_chat(user, chat_id):
        return JSONResponse({"error": "Chat not found."}, status_code=404)
    agent_runs.delete_chat_runs(user["id"], chat_id)
    return {"deleted": True}


@app.get("/api/tools")
async def list_tools(request: Request):
    user = current_user(request)
    if not user:
        return profile_required()
    if not privacy.has_current_consent(user["id"]):
        return consent_required()
    try:
        token = await users.user_access_token(user["id"])
    except users.IndmoneyUnavailable:
        return indmoney_unavailable()
    if not token:
        return {"mcpServer": MCP_RESOURCE, "connected": False, "toolCount": 0, "tools": [], "loginUrl": "/auth/indmoney/connect",
                "brokers": brokers.brokers_overview(user["id"])}
    try:
        session = await fetch_mcp_session(MCP_RESOURCE, token)
    except Exception as exc:
        raise HTTPException(502, str(exc)) from exc
    tools = filter_portfolio_tools(session["tools"])
    return {"mcpServer": MCP_RESOURCE, "connected": True, "toolCount": len(tools), "tools": [{"name": tool["name"], "description": tool.get("description", "")} for tool in tools],
            "brokers": brokers.brokers_overview(user["id"])}


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request):
    message = body.message
    provider = body.aiProvider or default_provider()
    if not message.strip() or len(message) > 8000:
        return JSONResponse({"error": "Provide a message with no more than 8,000 characters."}, status_code=400)
    user = current_user(request)
    if blocked := history_gate(user, needs_consent=True):
        return blocked
    if blocked := rate_limited(request, "chat", user["id"]):
        return blocked
    # One answer at a time per profile: monthly credits are checked before an answer and charged after it,
    # so parallel answers could spend past the balance, and each one takes a slot on the shared model.
    if user["id"] in _chats_in_flight:
        return JSONResponse(
            {"error": "Your previous question is still being answered. Wait for it to finish, then ask again.",
             "chatInFlight": True, "retryAfterSeconds": CHAT_IN_FLIGHT_RETRY_SECONDS},
            status_code=429, headers={"Retry-After": str(CHAT_IN_FLIGHT_RETRY_SECONDS)},
        )
    _chats_in_flight.add(user["id"])
    if wants_stream(request):
        return await _stream_chat(body, request, user, message, provider)
    try:
        # The whole answer (classifier, model calls, tools, a token-refresh retry) shares one time budget.
        with model_gate.chat_budget():
            return await _answer_chat(body, request, user, message, provider)
    finally:
        _chats_in_flight.discard(user["id"])


# Profiles with an answer being worked on (this process only; CA Mode runs one worker).
_chats_in_flight: set[str] = set()
CHAT_IN_FLIGHT_RETRY_SECONDS: Final = 5
# Past the model budget, tool calls (INDmoney's own timeouts) may still be finishing; then the request ends.
CHAT_BACKSTOP_GRACE_SECONDS: Final = 20
# Streamed answers still running (strong references: the event loop keeps only weak ones to tasks).
_stream_tasks: set[asyncio.Task[Response]] = set()
# Shutdown waits this long for them. Docker's stop_grace_period is 100 s and the scheduler stop below can take 10 s, so
# 80 s keeps the common case (no connection holding uvicorn's own 90 s graceful wait) inside the grace period; past it
# the container is killed anyway, so a longer wait would only be cut off.
STREAM_SHUTDOWN_WAIT_SECONDS: Final = 80


def wants_stream(request: Request) -> bool:
    """The browser asked for progress as server-sent events; older clients get today's plain answer."""
    return "text/event-stream" in request.headers.get("accept", "")


def _stream_task_done(task: asyncio.Task[Response]) -> None:
    _stream_tasks.discard(task)
    if not task.cancelled() and (exc := task.exception()) is not None:
        logger.error("chat_stream_task_failed", extra={"error": type(exc).__name__}, exc_info=exc)


async def _stream_chat(body: ChatRequest, request: Request, user: dict[str, Any], message: str, provider: str) -> Response:
    """The streaming ``POST /api/chat``: refusals keep their status codes; the answer runs in its own task.

    Called with the profile already in ``_chats_in_flight``; it is released here before the task starts, else by
    the task's own ``finally``, so a browser that goes away never loses the answer or the guard.
    """
    try:
        with model_gate.chat_budget():
            prepared = await _prepare_chat(body, request, user, message, provider)
    except BaseException:
        _chats_in_flight.discard(user["id"])
        raise
    if isinstance(prepared, Response):
        _chats_in_flight.discard(user["id"])
        return prepared
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    mapper = chat_stream.ProgressMapper()
    first = mapper.start()

    def on_event(event: str, data: dict) -> None:
        if (item := mapper.map(event, data)) is not None:
            queue.put_nowait(item)

    on_draft = chat_stream.DraftMapper(queue.put_nowait)

    async def answer() -> Response:
        try:
            # Inside the task, so the run sees this budget and listener (context variables are copied at creation).
            with model_gate.chat_budget(), model_gate.wait_listener(lambda: queue.put_nowait(mapper.waiting())):
                return await _run_chat(prepared, on_event, on_draft)
        finally:
            _chats_in_flight.discard(user["id"])

    task = asyncio.create_task(answer())
    _stream_tasks.add(task)
    task.add_done_callback(_stream_task_done)
    failure = {"status": 502, "trace": [], "error": chat_failure_message(None, "")}
    return StreamingResponse(
        chat_stream.events(task, queue, first, failure), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _run_agent_within_budget(*args: Any, **kwargs: Any) -> Any:
    """``run_agent`` cut off once the chat budget (``model_gate.chat_budget``) and a short grace are spent."""
    left = model_gate.remaining()
    if left is None:
        return await run_agent(*args, **kwargs)
    try:
        return await asyncio.wait_for(run_agent(*args, **kwargs), timeout=max(0.0, left) + CHAT_BACKSTOP_GRACE_SECONDS)
    except TimeoutError:
        logger.warning("chat_deadline_backstop", extra={"seconds": round(model_gate.chat_deadline_seconds())})
        raise AgentRunError(
            f"The answer took longer than {round(model_gate.chat_deadline_seconds())} seconds, the most CA Mode waits. "
            "Try again, or ask a shorter question.", [], code="chat_deadline",
        ) from None


@dataclass
class PreparedChat:
    """What ``_prepare_chat`` hands to ``_run_chat``: the checked request and a daily question slot it now owns."""
    body: ChatRequest
    request: Request
    user: dict[str, Any]
    message: str
    provider: str
    data: dict[str, Any]
    history: list[dict[str, Any]]
    saved_context: SavedContext | None
    context: PortfolioContext | None
    token: str | None
    reservation: limits.Reservation | None
    monthly_credits: int | None


async def _answer_chat(body: ChatRequest, request: Request, user: dict[str, Any], message: str, provider: str):
    prepared = await _prepare_chat(body, request, user, message, provider)
    if isinstance(prepared, Response):
        return prepared
    return await _run_chat(prepared)


async def _prepare_chat(
    body: ChatRequest, request: Request, user: dict[str, Any], message: str, provider: str,
) -> Response | PreparedChat:
    """Everything before the model runs: the chat, context, tools, token, daily slot and credit check.

    Returns a refusal response, or a ``PreparedChat`` whose reservation ``_run_chat`` must confirm or release.
    """
    data = chats.read_chat(user, body.chatId)
    if data is None:
        return JSONResponse({"error": "Chat not found in this account."}, status_code=404)
    if body.agentType != data["agentType"]:
        return JSONResponse({"error": "This conversation belongs to a different agent. Start a new chat to switch agents."}, status_code=409)
    history = data.get("messages", [])
    saved_context = retrieve_context(user, message, history, include_holdings=body.agentType == "portfolio")
    token = None
    context = None
    # Saved-goal tools are offered only to profiles that have a goal, and the calculator only to requests that read
    # as goal arithmetic, so every other request is unchanged.
    has_goals = memory.count_goals(user["id"]) > 0
    calculator = (
        [goal_portfolio.goal_calculator_tool(user_text=request_text(message, history))]
        if wants_goal_calculator(message, history) else []
    )
    if body.agentType != "portfolio":
        goal_tools = goal_portfolio.goal_tools(user, include_holdings=False) if has_goals else []
        if goal_tools or calculator:
            context = PortfolioContext(local_tools=tuple([*goal_tools, *calculator]))
    if body.agentType == "portfolio":
        try:
            token = await users.user_access_token(user["id"])
        except users.IndmoneyUnavailable:
            if not brokers.has_connection(user["id"]):
                return indmoney_unavailable()
            token = None  # answer from the broker and saved snapshots
        if not token and not brokers.has_connection(user["id"]):
            return auth_error("Connect your INDmoney account to use Portfolio Analyzer.")
        extra_tools = [investigations.investigation_tool(user, provider=provider, chat_id=data["id"])]
        if has_goals:
            extra_tools += [*goal_portfolio.goal_tools(user, include_holdings=True), fund_data.fund_comparison_tool(user)]
        extra_tools += calculator + brokers.broker_tools(user)
        context = snapshots.portfolio_context(user, extra_tools=extra_tools, extra_profile_context=brokers.context_line(user["id"]))
    try:
        reservation = limits.reserve_question(user["id"], now=limits.local_now(), capped=plans.has_daily_cap(user))
    except limits.DailyLimitReached as exc:
        return daily_limit_reached(exc)
    monthly_credits = plans.plan_of(user).monthly_credits
    if monthly_credits:
        try:
            credits.ensure_available(user["id"], monthly_credits, now=limits.local_now())
        except credits.CreditsExhausted as exc:
            limits.release_question(user["id"], reservation)
            return credits_exhausted(exc)
    return PreparedChat(
        body=body, request=request, user=user, message=message, provider=provider, data=data, history=history,
        saved_context=saved_context, context=context, token=token, reservation=reservation, monthly_credits=monthly_credits,
    )


async def _run_chat(
    prepared: PreparedChat, on_event: Callable[[str, dict], None] | None = None,
    on_draft: Callable[[str, str], None] | None = None,
) -> Response:
    """Run the agent for a prepared chat and build the response; owns the daily slot (confirm or release).

    ``on_event`` and ``on_draft`` (the answer text as the model writes it) are passed to every agent run only when
    set, so callers without a stream are unchanged.
    """
    body, user, message, provider = prepared.body, prepared.user, prepared.message, prepared.provider
    data, history, saved_context, context = prepared.data, prepared.history, prepared.saved_context, prepared.context
    reservation, monthly_credits = prepared.reservation, prepared.monthly_credits
    started = time.monotonic()

    def measure(outcome: Any, status: answer_metrics.Status, code: str | None = None) -> None:
        _record_answer_metric(prepared, outcome, status, code, started=started)

    progress = {**({"on_event": on_event} if on_event is not None else {}),
                **({"on_draft": on_draft} if on_draft is not None else {})}
    # The slot goes back unless an answer is returned (failures, reconnect prompts, cancelled requests).
    answered = False
    try:
        try:
            answer = await _run_agent_within_budget(
                message, MCP_RESOURCE, prepared.token, history, body.agentType, provider, context=context,
                saved_context=saved_context, plan_parts=task_parts(message), **progress,
            )
        except Exception as exc:
            if body.agentType == "portfolio" and is_indmoney_auth_error(exc):
                try:
                    refreshed_token = await users.user_access_token(user["id"], force_refresh=True)
                except users.IndmoneyUnavailable:
                    measure(exc, "failed", "indmoney_unavailable")
                    return indmoney_unavailable()
                if not refreshed_token:
                    measure(exc, "failed", "indmoney_auth")
                    return auth_error("Your INDmoney session has expired. Reconnect your account and try again.")
                try:
                    answer = await _run_agent_within_budget(
                        message, MCP_RESOURCE, refreshed_token, history, body.agentType, provider,
                        context=context, saved_context=saved_context, plan_parts=task_parts(message), **progress,
                    )
                except Exception as retry_exc:
                    if is_indmoney_auth_error(retry_exc):
                        measure(retry_exc, "failed", "indmoney_auth")
                        return auth_error("INDmoney rejected the renewed session. Reconnect your account and try again.")
                    exc = retry_exc
                else:
                    exc = None

            if exc is not None:
                code = getattr(exc, "code", None)
                # Fields only, never the message (it can quote the provider's reply); deploy/log-alerts.py counts codes.
                logger.warning("chat_answer_failed", extra={
                    "code": code or "unknown", "error": type(exc).__name__, "agent_type": body.agentType,
                    "provider": getattr(exc, "provider", None) or provider})
                if code is None:
                    # Not a failure the agent names (a bug, an unexpected reply): its type and frames to Sentry, if on.
                    error_reports.capture(exc)
                measure(exc, "failed", code or "unknown")
                details = str(exc)
                trace = getattr(exc, "trace", [])[:12]
                run_id = _save_agent_run(user, data, body, provider, exc, error=details)
                headers = {"X-Agent-Trace": trace_header(trace), **_run_header(run_id)}
                if code == "model_busy":
                    # Every model slot stayed taken: not a failure of this question, so say when to ask again.
                    retry_after = getattr(exc, "retry_after", None) or round(model_gate.queue_seconds())
                    return JSONResponse(
                        {"error": details, "modelBusy": True, "retryAfterSeconds": retry_after,
                         **({"runId": run_id} if run_id else {})},
                        status_code=503, headers={**headers, "Retry-After": str(retry_after)},
                    )
                if code == "chat_deadline":
                    return JSONResponse(
                        {"error": details, "chatDeadline": True, **({"runId": run_id} if run_id else {})},
                        status_code=504, headers=headers,
                    )
                return JSONResponse(
                    {"error": chat_failure_message(code, details), **({"code": code} if code else {}),
                     **({"runId": run_id} if run_id else {})}, status_code=502,
                    headers=headers,
                )
        answer_text = str(answer)
        if answer_text.strip():
            measure(answer, answer_metrics.outcome_status(getattr(answer, "events", None)))
        else:
            measure(answer, "failed", "empty_answer")
        trace = getattr(answer, "trace", [])[:12]
        run_id = _save_agent_run(user, data, body, provider, answer)
        if answer_text.strip():
            chats.append_turn(user, data, message, answer_text, trace, run_id=run_id)
        answered = bool(answer_text.strip())
        return PlainTextResponse(answer_text, headers={
            "X-Agent-Trace": trace_header(trace), **_run_header(run_id), **_questions_left_header(reservation, user),
            **(_charge_credits(user, monthly_credits, answer) if answered and monthly_credits else {}),
        })
    finally:
        if answered:
            limits.confirm_question(reservation)
        else:
            limits.release_question(user["id"], reservation)


def _save_agent_run(
    user: dict[str, Any], chat: dict[str, Any], body: ChatRequest, provider: str, outcome: Any, *, error: str | None = None,
) -> str | None:
    """Save the run behind an answer (or a failed attempt) for the Activity page; ``None`` when not saved."""
    events = getattr(outcome, "events", None)
    if not events:
        return None
    # The provider that answered (the fallback when the answer failed over), else the one asked.
    provider = getattr(outcome, "provider", None) or provider
    return agent_runs.save_run(
        user, chat_id=chat["id"], agent_type=body.agentType, provider=provider, question=body.message,
        events=events, verdict=getattr(outcome, "verdict", None), error=error,
    )


def _record_answer_metric(
    prepared: PreparedChat, outcome: Any, status: answer_metrics.Status, code: str | None, *, started: float,
) -> None:
    """One anonymous ``answer_metrics`` row for the admin page; never for private mode (``answer_metrics.py``)."""
    if not answer_metrics.is_enabled() or not snapshots.snapshots_allowed(prepared.user):
        return
    # The provider that answered (or last failed): the fallback when the answer failed over.
    answered_by = getattr(outcome, "provider", None) or prepared.provider
    answer_metrics.record(
        today=limits.local_now().date(), agent_type=prepared.body.agentType, status=status, code=code,
        provider=answered_by, failed_over=answered_by != prepared.provider,
        duration_ms=round((time.monotonic() - started) * 1000), events=getattr(outcome, "events", None),
    )


def _run_header(run_id: str | None) -> dict[str, str]:
    return {"X-Agent-Run": run_id} if run_id else {}


def _charge_credits(user: dict[str, Any], monthly_credits: int, answer: Any) -> dict[str, str]:
    """Charge an answer's tokens (``credits.py``) and return the balance left as ``X-Credits-Remaining``."""
    cost = credits.credits_for_tokens(credits.tokens_used(getattr(answer, "events", None)))
    try:
        left = credits.charge(user["id"], monthly_credits, cost, now=limits.local_now())
    except Exception:
        # The answer is already written; a failed charge must not lose it.
        logger.exception("Could not charge %s credits for an answer", cost)
        return {}
    return {"X-Credits-Remaining": str(left.remaining), "X-Credits-Charged": str(cost)}


def _questions_left_header(reservation: limits.Reservation | None, user: dict[str, Any]) -> dict[str, str]:
    """Today's remaining questions after this answer, only when the daily cap counted it."""
    if reservation is None:
        return {}
    remaining = plans.usage(user, now=limits.local_now())["remaining"]
    return {"X-Questions-Remaining": str(remaining)} if remaining is not None else {}


# ── Admin page (ADMIN_EMAILS) ──────────────────────────────────────────────────

class PlanChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: plans.PlanId


class ConfirmDeletion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The profile's name, typed again so a slip of the mouse deletes nothing.
    confirmName: str = Field(min_length=1, max_length=200)


def current_admin(request: Request) -> dict[str, Any] | None:
    """The admin signed in on this browser's admin cookie. Every admin path is a 404 while admin is off."""
    if not admin.is_enabled():
        raise HTTPException(404)
    return admin.admin_for_session(request.cookies.get(admin_cookie_name(request)))


def admin_required() -> JSONResponse:
    return JSONResponse(
        {"error": "Sign in as an admin to continue.", "adminRequired": True, "signInUrl": admin.START_PATH},
        status_code=401,
    )


def admin_cookie_options(request: Request) -> dict[str, Any]:
    return {**cookie_options(request), "key": admin_cookie_name(request), "max_age": admin.SESSION_SECONDS}


def _admin_page(request: Request, query: str = "") -> RedirectResponse:
    return RedirectResponse(request_origin(request) + admin.PAGE_PATH + query, status_code=302, headers={"Cache-Control": "no-store"})


@app.get(admin.START_PATH)
async def start_admin_sign_in(request: Request):
    """Send the operator to Google; the callback signs them in to the admin page only, never to a profile."""
    if not admin.is_enabled():
        raise HTTPException(404)
    url, values = accounts.start_sign_in(request_origin(request))
    sid = users.start_unbound_session(request.cookies.get(admin_cookie_name(request)), values)
    response = RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})
    response.set_cookie(value=sid, **admin_cookie_options(request))
    return response


async def finish_admin_sign_in(request: Request, sid: str) -> RedirectResponse:
    try:
        new_sid, email = await admin.finish_sign_in(sid, dict(request.query_params))
    except accounts.SignInError as exc:
        logger.warning("admin_sign_in_failed: %s", exc)
        return _admin_page(request, f"?error={exc.code}")
    except admin.NotAnAdmin:
        logger.warning("admin_sign_in_refused")
        return _admin_page(request, "?error=not_admin")
    logger.info("admin_signed_in", extra={"admin": email})
    response = _admin_page(request)
    response.set_cookie(value=new_sid, **admin_cookie_options(request))
    return response


@app.get(admin.PAGE_PATH, response_class=HTMLResponse)
async def admin_page() -> HTMLResponse:
    if not admin.is_enabled():
        raise HTTPException(404)
    return HTMLResponse(public_pages.admin_page())


@app.get("/api/admin/session")
async def admin_session(request: Request):
    return {"admin": current_admin(request), "signInUrl": admin.START_PATH}


@app.post("/api/admin/sign-out")
async def admin_sign_out(request: Request):
    current_admin(request)
    if sid := request.cookies.get(admin_cookie_name(request)):
        admin.sign_out(sid)
    response = JSONResponse({"admin": None})
    response.delete_cookie(admin_cookie_name(request), path="/", secure=is_secure_request(request))
    return response


@app.get("/api/admin/overview")
async def admin_overview(request: Request):
    if not current_admin(request):
        return admin_required()
    return admin.overview(now=limits.local_now())


@app.put("/api/admin/profiles/{user_id}/plan")
async def admin_set_plan(user_id: str, body: PlanChange, request: Request):
    if not (operator := current_admin(request)):
        return admin_required()
    if not plans.set_plan(user_id, body.plan):
        return _not_found("Profile")
    logger.info("admin_plan_changed", extra={"admin": operator["email"], "user_id": user_id, "plan": body.plan})
    return {"id": user_id, "plan": body.plan}


@app.post("/api/admin/profiles/{user_id}/clear-lockout")
async def admin_clear_lockout(user_id: str, request: Request):
    if not (operator := current_admin(request)):
        return admin_required()
    if not admin.clear_lockout(user_id):
        return _not_found("Profile")
    logger.info("admin_lockout_cleared", extra={"admin": operator["email"], "user_id": user_id})
    return {"id": user_id, "lockedUntil": None}


@app.post("/api/admin/profiles/{user_id}/sign-out")
async def admin_sign_out_profile(user_id: str, request: Request):
    if not (operator := current_admin(request)):
        return admin_required()
    if users.get_user(user_id) is None:
        return _not_found("Profile")
    ended = admin.sign_out_everywhere(user_id)
    logger.info("admin_profile_signed_out", extra={"admin": operator["email"], "user_id": user_id, "sessions": ended})
    return {"id": user_id, "sessionsEnded": ended}


@app.delete("/api/admin/profiles/{user_id}")
async def admin_delete_profile(user_id: str, body: ConfirmDeletion, request: Request):
    if not (operator := current_admin(request)):
        return admin_required()
    user = users.get_user(user_id)
    if user is None:
        return _not_found("Profile")
    if body.confirmName.strip().casefold() != user["displayName"].casefold():
        return JSONResponse({"error": "The name typed does not match this profile."}, status_code=422)
    await remove_profile(user)
    logger.info("admin_profile_deleted", extra={"admin": operator["email"], "user_id": user_id})
    return {"id": user_id, "deleted": True}


@app.post("/api/admin/backups", status_code=201)
async def admin_create_backup(request: Request):
    if not (operator := current_admin(request)):
        return admin_required()
    try:
        path = await asyncio.to_thread(backup.create_backup)
    except backup.BackupError as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    logger.info("admin_backup_created", extra={"admin": operator["email"]})
    return {"file": path.name, **backup.status()}


# ── Public pages: app shell, privacy policy, terms, pricing, crawler files, 404 ───────────────

@app.get("/", response_class=HTMLResponse)
@app.get("/index.html", response_class=HTMLResponse, include_in_schema=False)
async def index(request: Request) -> HTMLResponse:
    return HTMLResponse(public_pages.app_shell(request_origin(request)))


@app.get(public_pages.PRIVACY_PATH, response_class=HTMLResponse)
async def privacy_policy() -> HTMLResponse:
    return HTMLResponse(public_pages.privacy_page())


@app.get(public_pages.TERMS_PATH, response_class=HTMLResponse)
async def terms() -> HTMLResponse:
    return HTMLResponse(public_pages.terms_page())


@app.get(public_pages.PRICING_PATH, response_class=HTMLResponse)
async def pricing() -> HTMLResponse:
    return HTMLResponse(public_pages.pricing_page())


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots(request: Request) -> PlainTextResponse:
    return PlainTextResponse(public_pages.robots_txt(request_origin(request)))


@app.get("/sitemap.xml")
async def sitemap(request: Request) -> Response:
    return Response(public_pages.sitemap_xml(request_origin(request)), media_type="application/xml")


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
    """Serve the HTML 404 page for unknown pages; API and OAuth paths keep FastAPI's JSON errors."""
    if exc.status_code == 404 and request.method in {"GET", "HEAD"} and not public_pages.is_api_path(request.url.path):
        return HTMLResponse(public_pages.not_found_page(), status_code=404)
    return await http_exception_handler(request, exc)


if PUBLIC_DIR.exists():
    app.mount("/", StaticFiles(directory=PUBLIC_DIR), name="static")
