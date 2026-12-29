"""End-to-end browser test of a built image: python e2e/chat_flow.py http://127.0.0.1:8080

Run against a container started with AUTH_MODE=local, APP_ORIGIN equal to the URL given here, and the model
pointed at e2e/stub_model.py (the CI job "e2e" in .github/workflows/ci.yml does all of it). In Chromium:

1. create a profile (name and PIN), confirm the recovery code was saved, and accept the privacy notice;
2. switch profile and unlock it again with the PIN (the sealed keys are opened from the PIN, not a cookie);
3. ask a general finance question from the home page and see the stub's answer stream into the chat.

Each step waits with Playwright's expect(), which raises on a timeout; a failure saves a screenshot and the
page's HTML next to E2E_ARTIFACTS (default e2e-artifacts/) for the CI artifact. Exit status 0 on success.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

NAME = "E2E Tester"
PIN = "246813"
QUESTION = "What is an index fund?"
# Pieces of e2e/stub_model.py's ANSWER: the start arrives in the first chunks, the end in the last.
ANSWER_START = "An index fund is a mutual fund"
ANSWER_END = "This answer comes from the end to end stub model."
TIMEOUT_MS = 30_000


def step(message: str) -> None:
    print(f"e2e: {message}", flush=True)


def create_profile(page: Page) -> None:
    step("create a profile")
    gate = page.locator("#profile-gate")
    expect(gate).to_be_visible()
    # A copy without profiles opens on the form; one with profiles lists them first.
    create_form = page.locator("#profile-create-form")
    expect(page.locator("#profile-create-form:visible, #show-create-profile:visible").first).to_be_visible()
    if not create_form.is_visible():
        page.click("#show-create-profile")
    expect(create_form).to_be_visible()
    page.fill("#create-name", NAME)
    page.fill("#create-pin", PIN)
    page.fill("#create-pin-confirm", PIN)
    page.click("#profile-create-form [type=submit]")

    step("confirm the recovery code was saved")
    expect(page.locator("#recovery-code-value")).to_have_text(re.compile(r"^[A-Z0-9]{4}(-[A-Z0-9]{4})+$"))
    page.check("#recovery-saved")
    page.click("#recovery-continue")

    step("accept the privacy notice")
    expect(page.locator("#consent-form")).to_be_visible()
    expect(page.locator("#consent-notice")).not_to_be_empty()
    page.check("#consent-ack")
    page.click("#consent-form [type=submit]")
    expect(gate).to_be_hidden()


def unlock_again(page: Page) -> None:
    step("switch profile, then unlock with the PIN")
    page.locator("#account-trigger, #topbar-account").locator("visible=true").first.click()
    page.click("#switch-profile")
    gate = page.locator("#profile-gate")
    expect(gate).to_be_visible()
    page.locator("#profile-list button", has_text=NAME).first.click()
    expect(page.locator("#profile-unlock-form")).to_be_visible()
    page.fill("#unlock-pin", PIN)
    page.click("#profile-unlock-form [type=submit]")
    expect(gate).to_be_hidden()


def ask(page: Page) -> None:
    step("ask a general finance question")
    page.goto("/#/home")
    expect(page.locator("#home-ask-input")).to_be_visible()
    page.fill("#home-ask-input", QUESTION)
    with page.expect_response(lambda response: response.url.endswith("/api/chat")
                              and response.request.method == "POST") as chat:
        page.locator("#home-ask [type=submit]").click()
    response = chat.value
    content_type = response.headers.get("content-type", "")
    if response.status != 200 or "text/event-stream" not in content_type:
        raise AssertionError(f"/api/chat answered {response.status} {content_type}, not a 200 event stream")

    step("see the answer stream in")
    answer = page.locator("#messages .message.assistant .message-body").last
    expect(answer).to_contain_text(ANSWER_START, timeout=60_000)
    expect(answer).to_contain_text(ANSWER_END, timeout=60_000)
    expect(page.locator("#messages .message.user").last).to_contain_text(QUESTION)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url")
    parser.add_argument("--headed", action="store_true", help="show the browser")
    args = parser.parse_args()
    artifacts = Path(os.environ.get("E2E_ARTIFACTS", "e2e-artifacts"))

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.headed)
        # No service worker: it would answer from its cache instead of the image under test.
        context = browser.new_context(base_url=args.base_url.rstrip("/"), service_workers="block",
                                      viewport={"width": 1280, "height": 900})
        context.set_default_timeout(TIMEOUT_MS)
        page = context.new_page()
        page_errors: list[str] = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on("console", lambda message: message.type == "error" and print(f"console: {message.text}"))
        try:
            page.goto("/")
            create_profile(page)
            unlock_again(page)
            ask(page)
            if page_errors:
                raise AssertionError(f"the page threw: {page_errors}")
        except Exception:
            artifacts.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(artifacts / "failure.png"), full_page=True)
            (artifacts / "failure.html").write_text(page.content())
            raise
        finally:
            browser.close()
    step("passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
