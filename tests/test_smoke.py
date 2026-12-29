"""scripts/smoke.py against the real app (through the test client), and its failure reports."""

from __future__ import annotations

import pytest

from app import main
from scripts import smoke


def client_fetch(client, *, https: bool = False):
    headers = {"x-forwarded-proto": "https"} if https else {}

    def fetch(path: str) -> smoke.Response:
        reply = client.get(path, headers=headers)
        return smoke.Response(reply.status_code, dict(reply.headers), reply.content)

    return fetch


@pytest.fixture
def model_ok(monkeypatch):
    async def ready():
        return None

    monkeypatch.setattr(main, "_ollama_ready", ready)


def test_the_app_passes_the_smoke_test(client, model_ok):
    report = smoke.run(client_fetch(client), https=False)

    assert report.failures == []
    assert report.notes == ["revision: unknown"]


def test_over_https_the_app_sends_hsts(client, model_ok):
    report = smoke.run(client_fetch(client, https=True), https=True)

    assert report.failures == []


def test_a_sleeping_model_is_reported_but_only_counted_when_required(client, monkeypatch):
    async def asleep():
        return "unreachable (ConnectTimeout)"

    monkeypatch.setattr(main, "_ollama_ready", asleep)

    relaxed = smoke.run(client_fetch(client), https=False)
    strict = smoke.run(client_fetch(client), https=False, require_model=True)

    assert relaxed.failures == []
    assert "/readyz model check: unreachable (ConnectTimeout) (not counted; --require-model counts it)" in relaxed.notes
    assert strict.failures == ["/readyz model check: unreachable (ConnectTimeout)"]


def test_missing_headers_hsts_and_broken_assets_fail(client, model_ok):
    real = client_fetch(client)

    def broken(path: str) -> smoke.Response:
        response = real(path)
        if path.startswith("/js/"):
            return smoke.Response(404, {"content-type": "text/html"}, b"")
        if path == "/privacy":
            headers = {key: value for key, value in response.headers.items() if key.lower() != "x-frame-options"}
            return smoke.Response(response.status, headers, response.body)
        return response

    report = smoke.run(broken, https=True)

    assert "/privacy: X-Frame-Options is '', expected it to contain 'DENY'" in report.failures
    assert "/: no Strict-Transport-Security header over HTTPS" in report.failures
    assert any(failure.startswith("/js/app.js?v=") and "answered 404" in failure for failure in report.failures)


def test_a_down_app_fails_every_probe():
    def down(path: str) -> smoke.Response:
        return smoke.Response(502, {"content-type": "text/html"}, b"Bad gateway")

    report = smoke.run(down, https=False)

    assert "/healthz answered 502" in report.failures
    assert "/readyz answered 502 without its checks" in report.failures
    assert "/ answered 502 text/html" in report.failures


def test_wait_for_revision_returns_once_the_server_runs_the_commit():
    answers = iter(["old", "old", "new"])
    sleeps: list[float] = []

    def fetch(path: str) -> smoke.Response:
        assert path.startswith("/revision.txt?check=")
        return smoke.Response(200, {}, f"{next(answers)}\n".encode())

    seen = smoke.wait_for_revision(fetch, "new", 900, interval=20, clock=lambda: 0.0, sleep=sleeps.append)

    assert seen is None
    assert sleeps == [20, 20]


def test_wait_for_revision_gives_up_with_what_the_server_reports():
    times = iter([0.0, 0.0, 30.0, 61.0, 61.0])

    def fetch(path: str) -> smoke.Response:
        return smoke.Response(200, {}, b"old\n")

    seen = smoke.wait_for_revision(fetch, "new", 60, interval=20, clock=lambda: next(times), sleep=lambda _: None)

    assert seen == "old"


def test_wait_for_revision_survives_an_unreachable_server():
    calls = iter([OSError("connection refused"), b"new"])

    def fetch(path: str) -> smoke.Response:
        answer = next(calls)
        if isinstance(answer, OSError):
            raise answer
        return smoke.Response(200, {}, answer)

    assert smoke.wait_for_revision(fetch, "new", 60, interval=1, clock=lambda: 0.0, sleep=lambda _: None) is None


def test_main_refuses_a_url_that_is_not_http():
    with pytest.raises(ValueError, match="not an http"):
        smoke.main(["file:///etc/passwd"])


def test_main_fails_when_the_revision_never_arrives(monkeypatch, capsys):
    monkeypatch.setattr(smoke, "wait_for_revision", lambda fetch, expected, wait: "old")

    assert smoke.main(["https://staging.example.com", "--expect-revision", "new", "--wait", "5"]) == 1
    assert "still reports old, not new, after 5 s" in capsys.readouterr().out


def test_main_reports_a_pass_and_a_failure(client, model_ok, monkeypatch, capsys):
    monkeypatch.setattr(smoke, "http_fetch", lambda base: client_fetch(client))

    assert smoke.main(["http://127.0.0.1:8080"]) == 0
    assert "ok: http://127.0.0.1:8080 passed the smoke test" in capsys.readouterr().out

    monkeypatch.setattr(smoke, "http_fetch", lambda base: lambda path: smoke.Response(500, {}, b""))
    assert smoke.main(["http://127.0.0.1:8080"]) == 1
    assert "FAIL: /healthz answered 500" in capsys.readouterr().out
