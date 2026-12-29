"""Smoke test a running CA Mode: python -m scripts.smoke https://<host> [--expect-revision <commit> --wait 900].

Checks what every deploy must keep working, without signing in or calling the model:

- ``/healthz`` answers ``{"ok": true}`` (liveness);
- ``/readyz`` answers JSON and its database check is ``ok``. Its model check is only reported: a sleeping
  Mac makes production's ``/readyz`` 503 while the site works, and a deploy is never judged on that
  (``--require-model`` makes it count);
- the public pages (the app shell, privacy, terms, pricing, robots.txt) answer 200, and an unknown page 404;
- the app shell's stylesheet and script load with the cache-buster ``index.html`` names (``/js/app.js?v=…``);
- the security headers (CSP, nosniff, frame denial, referrer and permissions policies, and HSTS on HTTPS).

With ``--expect-revision`` it first waits (up to ``--wait`` seconds) until ``/revision.txt`` names that commit,
so CI never passes the image a server ran before. Standard library only, so CI runs it without installing
the app. Exit status 0 when every check passes, 1 otherwise. docs/hosting.md, "Staging and promotion".
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

USER_AGENT = "ca-mode-smoke/1"
TIMEOUT_SECONDS = 15
PUBLIC_PAGES = ("/", "/privacy", "/terms", "/pricing")
# Every header the app sets (app/main.py security_headers), with a part its value must contain.
SECURITY_HEADERS = {
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=()",
}
HSTS = "Strict-Transport-Security"
# Assets index.html loads with a cache-buster, e.g. <script src="/js/app.js?v=62">.
ASSET_PATTERN = re.compile(r"""(?:src|href)="(/(?:js|css)/[\w.-]+\.(?:js|css)\?v=[\w.-]+)\"""")


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def header(self, name: str) -> str:
        return next((value for key, value in self.headers.items() if key.lower() == name.lower()), "")

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


Fetch = Callable[[str], Response]


def http_fetch(base: str) -> Fetch:
    """GET ``base + path`` over HTTP(S), returning error statuses rather than raising."""
    if urllib.parse.urlsplit(base).scheme not in ("http", "https"):
        raise ValueError(f"{base} is not an http(s) URL")

    def fetch(path: str) -> Response:
        request = urllib.request.Request(base + path, headers={"User-Agent": USER_AGENT})  # noqa: S310 - scheme checked above
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as reply:  # noqa: S310 - scheme checked above
                return Response(reply.status, dict(reply.headers.items()), reply.read())
        except urllib.error.HTTPError as error:
            return Response(error.code, dict(error.headers.items()), error.read())

    return fetch


@dataclass
class Report:
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def check(self, ok: bool, message: str) -> bool:
        if not ok:
            self.failures.append(message)
        return ok


def _json(response: Response) -> dict[str, object] | None:
    try:
        value = json.loads(response.body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def check_probes(fetch: Fetch, report: Report, *, require_model: bool) -> None:
    health = fetch("/healthz")
    report.check(health.status == 200 and _json(health) == {"ok": True}, f"/healthz answered {health.status}")

    ready = fetch("/readyz")
    body = _json(ready)
    checks = body.get("checks") if body else None
    if not report.check(isinstance(checks, dict), f"/readyz answered {ready.status} without its checks"):
        return
    assert isinstance(checks, dict)  # noqa: S101 - narrows the type for mypy; checked just above
    report.check(checks.get("database") == "ok", f"/readyz database check: {checks.get('database')}")
    model = checks.get("model")
    if model != "ok":
        if require_model:
            report.check(False, f"/readyz model check: {model}")
        else:
            report.notes.append(f"/readyz model check: {model} (not counted; --require-model counts it)")


def check_pages(fetch: Fetch, report: Report, *, https: bool) -> None:
    shell = None
    for path in PUBLIC_PAGES:
        page = fetch(path)
        if report.check(page.status == 200 and "text/html" in page.header("Content-Type"),
                        f"{path} answered {page.status} {page.header('Content-Type')}"):
            check_headers(page, path, report, https=https)
        if path == "/":
            shell = page
    robots = fetch("/robots.txt")
    report.check(robots.status == 200 and "User-agent" in robots.text, f"/robots.txt answered {robots.status}")
    missing = fetch("/smoke-test-page-that-does-not-exist")
    report.check(missing.status == 404, f"an unknown page answered {missing.status}, not 404")
    if shell is not None and shell.status == 200:
        check_assets(fetch, shell.text, report)


def check_headers(response: Response, path: str, report: Report, *, https: bool) -> None:
    for name, expected in SECURITY_HEADERS.items():
        value = response.header(name)
        report.check(expected in value, f"{path}: {name} is {value!r}, expected it to contain {expected!r}")
    if https:
        report.check(response.header(HSTS).startswith("max-age="), f"{path}: no {HSTS} header over HTTPS")


def check_assets(fetch: Fetch, shell_html: str, report: Report) -> None:
    assets = ASSET_PATTERN.findall(shell_html)
    stylesheet = next((path for path in assets if path.startswith("/css/")), None)
    script = next((path for path in assets if path.startswith("/js/app.js")), None)
    for path, kind in ((stylesheet, "css"), (script, "javascript")):
        if not report.check(path is not None, f"the app shell names no cache-busted {kind} asset"):
            continue
        assert path is not None  # noqa: S101 - narrows the type for mypy; checked just above
        asset = fetch(path)
        report.check(asset.status == 200 and kind in asset.header("Content-Type") and len(asset.body) > 0,
                     f"{path} answered {asset.status} {asset.header('Content-Type')}")


def wait_for_revision(fetch: Fetch, expected: str, wait_seconds: float, *, interval: float = 20,
                      clock: Callable[[], float] = time.monotonic,
                      sleep: Callable[[float], None] = time.sleep) -> str | None:
    """Poll ``/revision.txt`` until it names ``expected``; return the last revision seen when it never does."""
    deadline = clock() + wait_seconds
    attempt = 0
    while True:
        attempt += 1
        try:
            # The query keeps a proxy or browser cache from answering for the server.
            response = fetch(f"/revision.txt?check={attempt}-{int(clock())}")
            seen = response.text.strip() if response.status == 200 else f"HTTP {response.status}"
        except OSError as error:
            seen = f"unreachable ({type(error).__name__})"
        if seen == expected:
            return None
        if clock() >= deadline:
            return seen
        print(f"waiting for {expected[:12]}: the server reports {seen[:40]}", flush=True)
        sleep(interval)


def run(fetch: Fetch, *, https: bool, require_model: bool = False) -> Report:
    report = Report()
    revision = fetch("/revision.txt")
    report.notes.append(f"revision: {revision.text.strip() if revision.status == 200 else 'unknown'}")
    check_probes(fetch, report, require_model=require_model)
    check_pages(fetch, report, https=https)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url", help="the app's address, e.g. https://camode.example.com")
    parser.add_argument("--expect-revision", help="first wait until /revision.txt names this commit")
    parser.add_argument("--wait", type=float, default=0, help="seconds to wait for --expect-revision (default 0)")
    parser.add_argument("--require-model", action="store_true", help="fail when /readyz's model check fails")
    args = parser.parse_args(argv)

    base = args.base_url.rstrip("/")
    fetch = http_fetch(base)
    if args.expect_revision:
        seen = wait_for_revision(fetch, args.expect_revision, args.wait)
        if seen is not None:
            print(f"FAIL: {base} still reports {seen}, not {args.expect_revision}, after {args.wait:.0f} s")
            return 1
    try:
        report = run(fetch, https=base.startswith("https://"), require_model=args.require_model)
    except OSError as error:
        print(f"FAIL: {base} could not be reached: {error}")
        return 1
    for note in report.notes:
        print(f"note: {note}")
    for failure in report.failures:
        print(f"FAIL: {failure}")
    if report.failures:
        return 1
    print(f"ok: {base} passed the smoke test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
