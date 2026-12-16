"""deploy/log-alerts.py: counting failure events in the app's log and alerting above a threshold."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "log-alerts.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("log_alerts", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


log_alerts = _load()

LOG = """\
INFO:ca_mode.main:profile_signed_in user_id=abc
WARNING:ca_mode.agent:provider_failover provider=openrouter fallback=openai code=provider_error
app-1  | WARNING:ca_mode.agent:provider_failover provider=openrouter fallback=openai code=provider_unavailable
ERROR:ca_mode.agent:agent_run_failed
Traceback (most recent call last):
  File "x.py", line 1, in agent_run_failed
ERROR:ca_mode.main:chat_answer_failed code=provider_error provider=openai agent_type=finance
WARNING:ca_mode.agent:provider_timeout provider=openai timeout_seconds=60
WARNING:ca_mode.snapshots:snapshot_refresh_failed user_id=abc
INFO:     10.0.0.1:1234 - "POST /api/chat HTTP/1.1" 502
INFO:ca_mode.main:note mentions provider_failover in passing
"""


def test_counts_messages_and_codes_and_ignores_other_text():
    counts = log_alerts.count_events(LOG.splitlines(), log_alerts.DEFAULT_THRESHOLDS)
    assert counts == {
        "agent_run_failed": 1, "provider_error": 2, "provider_failover": 2,
        "provider_timeout": 1, "snapshot_refresh_failed": 1,
    }


def test_thresholds_from_settings():
    thresholds = log_alerts.parse_thresholds(" agent_run_failed=2, model_call_retry=20 ")
    assert thresholds["agent_run_failed"] == 2
    assert thresholds["model_call_retry"] == 20
    assert thresholds["provider_failover"] == log_alerts.DEFAULT_THRESHOLDS["provider_failover"]
    for bad in ("agent_run_failed", "agent_run_failed=0", "x y=3", "agent_run_failed=two"):
        with pytest.raises(ValueError):
            log_alerts.parse_thresholds(bad)


def test_due_waits_out_the_repeat_period():
    over = {"agent_run_failed": 6, "provider_failover": 9}
    state = {"agent_run_failed": 1_800_000_000.0}
    assert log_alerts.due(over, state, now=1_800_000_000.0 + 60, repeat_seconds=7200) == {"provider_failover": 9}
    assert log_alerts.due(over, state, now=1_800_000_000.0 + 7200, repeat_seconds=7200) == over


def test_message_has_counts_only():
    text = log_alerts.message("ca-mode", "15m", {"provider_error": 7}, log_alerts.DEFAULT_THRESHOLDS)
    assert text == ("CA Mode on ca-mode: provider_error 7 (threshold 5) in the last 15m. "
                    "See: docker compose logs --since 15m app")


def _run(monkeypatch, tmp_path, log: str, *args: str, env: dict[str, str] | None = None) -> tuple[int, list[tuple[str, str]]]:
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(log_alerts, "send", lambda url, text: sent.append((url, text)))
    monkeypatch.setattr(sys, "stdin", io.StringIO(log))
    monkeypatch.setenv("CA_MODE_DEPLOY_DIR", str(tmp_path))
    monkeypatch.setenv("CA_MODE_ALERT_STATE", str(tmp_path / "state.json"))
    for name in ("CA_MODE_ALERT_URL", "CA_MODE_ALERT_THRESHOLDS", "CA_MODE_ALERT_WINDOW", "CA_MODE_ALERT_REPEAT_MINUTES"):
        monkeypatch.delenv(name, raising=False)
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)
    return log_alerts.main(["--stdin", *args]), sent


def test_quiet_log_sends_nothing(monkeypatch, tmp_path, capsys):
    status, sent = _run(monkeypatch, tmp_path, LOG, env={"CA_MODE_ALERT_URL": "https://ntfy.example/topic"})
    assert (status, sent) == (0, [])
    assert "provider_failover=2" in capsys.readouterr().out
    assert not (tmp_path / "state.json").exists()


def test_alerts_once_then_waits(monkeypatch, tmp_path):
    spike = "ERROR:ca_mode.agent:agent_run_failed\n" * 5
    # The URL comes from the deploy folder's .env, as on the server.
    (tmp_path / ".env").write_text("CA_MODE_ALERT_URL='https://ntfy.example/topic'\n")
    status, sent = _run(monkeypatch, tmp_path, spike)
    assert status == 0
    assert len(sent) == 1 and sent[0][0] == "https://ntfy.example/topic"
    assert "agent_run_failed 5 (threshold 5)" in sent[0][1]
    assert "agent_run_failed" in json.loads((tmp_path / "state.json").read_text())
    _, sent_again = _run(monkeypatch, tmp_path, spike)
    assert sent_again == []


def test_dry_run_sends_and_remembers_nothing(monkeypatch, tmp_path, capsys):
    spike = "WARNING:ca_mode.agent:provider_failover code=provider_error\n" * 5
    status, sent = _run(monkeypatch, tmp_path, spike, "--dry-run", env={"CA_MODE_ALERT_URL": "https://ntfy.example/topic"})
    assert (status, sent) == (0, [])
    assert "would send: CA Mode on" in capsys.readouterr().out
    assert not (tmp_path / "state.json").exists()


def test_bad_settings_exit_with_usage_error(monkeypatch, tmp_path):
    assert _run(monkeypatch, tmp_path, "", env={"CA_MODE_ALERT_WINDOW": "15 minutes"})[0] == 2
    assert _run(monkeypatch, tmp_path, "", env={"CA_MODE_ALERT_THRESHOLDS": "agent_run_failed=0"})[0] == 2


def test_send_refuses_a_non_http_address():
    with pytest.raises(ValueError):
        log_alerts.send("file:///etc/passwd", "x")


def test_reads_the_app_log_with_docker_compose(monkeypatch, tmp_path):
    calls = []

    class Done:
        stdout = "ERROR:ca_mode.agent:agent_run_failed\n"

    def fake_run(command, **kwargs):
        calls.append((command, kwargs["cwd"]))
        return Done()

    monkeypatch.setattr(log_alerts.subprocess, "run", fake_run)
    assert log_alerts.read_logs(tmp_path, "15m") == ["ERROR:ca_mode.agent:agent_run_failed"]
    assert calls == [(["docker", "compose", "logs", "--since", "15m", "--no-color", "--no-log-prefix", "app"], tmp_path)]
