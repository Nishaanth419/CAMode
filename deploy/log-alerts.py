#!/usr/bin/env python3
"""Alert when the hosted app logs too many failures (docs/hosting.md, "Uptime checks and alerts").

Run by ``ca-mode-log-alerts.timer`` every 15 minutes, on the server, with the system ``python3`` (standard library
only). It reads the app's log for the last ``CA_MODE_ALERT_WINDOW`` (``docker compose logs --since 15m app`` in
``CA_MODE_DEPLOY_DIR``), counts these events and POSTs one plain-text line to ``CA_MODE_ALERT_URL`` when any count
reaches its threshold:

    agent_run_failed         an answer's agent run raised (app/agent.py)
    provider_error           an answer failed because the AI provider returned an error (code=provider_error)
    provider_failover        the main provider failed and the backup answered
    provider_timeout         a model call timed out
    snapshot_refresh_failed  a scheduled portfolio snapshot failed

An event counts when it is a log line's message (``WARNING:ca_mode.agent:provider_failover ...``) or its ``code=``
field (``WARNING:ca_mode:chat_answer_failed code=provider_error ...``). The alert carries counts only, never log
text. One event alerts again only after ``CA_MODE_ALERT_REPEAT_MINUTES`` (120), remembered in ``CA_MODE_ALERT_STATE``.

    python3 log-alerts.py --dry-run          counts and what it would send; sends and remembers nothing
    docker compose logs app | python3 log-alerts.py --stdin --dry-run
    CA_MODE_ALERT_THRESHOLDS="agent_run_failed=3,provider_failover=10"   change some thresholds
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterable
from pathlib import Path

DEFAULT_THRESHOLDS: dict[str, int] = {
    "agent_run_failed": 5,
    "provider_error": 5,
    "provider_failover": 5,
    "provider_timeout": 5,
    "snapshot_refresh_failed": 3,
}
DEFAULT_WINDOW = "15m"
DEFAULT_REPEAT_MINUTES = 120
DEFAULT_STATE = "/srv/ca-mode/update/log-alerts.json"

# app/logs.py writes "LEVEL:logger:message key=value ..."; `docker compose logs` may put "app-1  | " in front.
_LINE = re.compile(r"^(?:[\w.-]+\s+\|\s?)?(?:DEBUG|INFO|WARNING|ERROR|CRITICAL):[^:\s]+:(?P<event>[A-Za-z_]\w*)(?P<rest>.*)$")
_CODE = re.compile(r"(?:^|\s)code=(?P<code>[A-Za-z_]\w*)")
_WINDOW = re.compile(r"^[1-9]\d*[smh]$")


def parse_thresholds(text: str | None) -> dict[str, int]:
    """``DEFAULT_THRESHOLDS`` with ``name=count`` pairs from ``text`` applied; unknown names may be added."""
    thresholds = dict(DEFAULT_THRESHOLDS)
    for item in (text or "").split(","):
        if not item.strip():
            continue
        name, _, value = item.partition("=")
        if not re.fullmatch(r"[A-Za-z_]\w*", name.strip()) or not value.strip().isdigit() or int(value) < 1:
            raise ValueError(f"CA_MODE_ALERT_THRESHOLDS: expected name=count (count at least 1), got {item.strip()!r}")
        thresholds[name.strip()] = int(value)
    return thresholds


def count_events(lines: Iterable[str], names: Iterable[str]) -> dict[str, int]:
    """How many times each of ``names`` appears as a line's message or ``code=`` field."""
    wanted = set(names)
    counts = dict.fromkeys(sorted(wanted), 0)
    for line in lines:
        match = _LINE.match(line.strip())
        if not match:
            continue
        found = {match["event"]}
        if code := _CODE.search(match["rest"]):
            found.add(code["code"])
        for name in found & wanted:
            counts[name] += 1
    return counts


def over_threshold(counts: dict[str, int], thresholds: dict[str, int]) -> dict[str, int]:
    return {name: count for name, count in counts.items() if count >= thresholds[name]}


def due(over: dict[str, int], state: dict[str, float], *, now: float, repeat_seconds: float) -> dict[str, int]:
    """The events over their threshold that have not alerted within ``repeat_seconds``."""
    return {name: count for name, count in over.items() if now - state.get(name, 0.0) >= repeat_seconds}


def message(host: str, window: str, alerting: dict[str, int], thresholds: dict[str, int]) -> str:
    parts = ", ".join(f"{name} {count} (threshold {thresholds[name]})" for name, count in sorted(alerting.items()))
    return f"CA Mode on {host}: {parts} in the last {window}. See: docker compose logs --since {window} app"


def read_state(path: Path) -> dict[str, float]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return {str(key): float(value) for key, value in data.items() if isinstance(value, int | float)} if isinstance(data, dict) else {}


def write_state(path: Path, state: dict[str, float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(state, sort_keys=True))
    partial.replace(path)


def env_file_value(directory: Path, name: str) -> str:
    """The last ``name=value`` in ``directory/.env`` (Compose's file), quotes removed; ``""`` when absent."""
    try:
        lines = (directory / ".env").read_text().splitlines()
    except OSError:
        return ""
    value = ""
    for line in lines:
        key, sep, rest = line.strip().partition("=")
        if sep and key.strip() == name:
            value = rest.strip().strip("'\"")
    return value


def setting(directory: Path, name: str, default: str = "") -> str:
    return os.environ.get(name) or env_file_value(directory, name) or default


def read_logs(directory: Path, window: str) -> list[str]:
    result = subprocess.run(  # noqa: S603 - fixed command, window checked against _WINDOW
        ["docker", "compose", "logs", "--since", window, "--no-color", "--no-log-prefix", "app"],  # noqa: S607
        cwd=directory, capture_output=True, text=True, check=True, timeout=120,
    )
    return result.stdout.splitlines()


def send(url: str, text: str) -> None:
    if not url.startswith(("https://", "http://")):
        raise ValueError("CA_MODE_ALERT_URL must be an http(s) address")
    request = urllib.request.Request(url, data=text.encode(), method="POST", headers={"Content-Type": "text/plain"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=10):  # noqa: S310 - the operator's alert address, scheme checked
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print what would be sent; send and remember nothing")
    parser.add_argument("--stdin", action="store_true", help="read log lines from stdin instead of docker compose")
    args = parser.parse_args(argv)

    directory = Path(os.environ.get("CA_MODE_DEPLOY_DIR", "/srv/ca-mode/app"))
    window = setting(directory, "CA_MODE_ALERT_WINDOW", DEFAULT_WINDOW)
    if not _WINDOW.match(window):
        print(f"log-alerts: CA_MODE_ALERT_WINDOW must look like 15m, 1h or 900s, got {window!r}", file=sys.stderr)
        return 2
    try:
        thresholds = parse_thresholds(setting(directory, "CA_MODE_ALERT_THRESHOLDS"))
        repeat_seconds = 60 * int(setting(directory, "CA_MODE_ALERT_REPEAT_MINUTES", str(DEFAULT_REPEAT_MINUTES)))
    except ValueError as exc:
        print(f"log-alerts: {exc}", file=sys.stderr)
        return 2
    state_path = Path(setting(directory, "CA_MODE_ALERT_STATE", DEFAULT_STATE))
    url = setting(directory, "CA_MODE_ALERT_URL")

    lines = sys.stdin.read().splitlines() if args.stdin else read_logs(directory, window)
    counts = count_events(lines, thresholds)
    print("log-alerts: last " + window + ": " + ", ".join(f"{name}={count}" for name, count in counts.items()))
    now = time.time()
    state = read_state(state_path)
    alerting = due(over_threshold(counts, thresholds), state, now=now, repeat_seconds=repeat_seconds)
    if not alerting:
        return 0
    text = message(socket.gethostname(), window, alerting, thresholds)
    if args.dry_run:
        print(f"log-alerts: would send{'' if url else ' (no CA_MODE_ALERT_URL set)'}: {text}")
        return 0
    print(f"log-alerts: ALERT {text}")
    if url:
        send(url, text)
    else:
        print("log-alerts: CA_MODE_ALERT_URL is not set; the alert is only in the journal", file=sys.stderr)
    write_state(state_path, {**state, **dict.fromkeys(alerting, now)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
