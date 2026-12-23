# Testing and evals

Moved out of the always-loaded CLAUDE.md. Read this when adding tests, changing fixtures, or before touching the agent, router, planner, tools or prompts. Folder rules: [../../tests/CLAUDE.md](../../tests/CLAUDE.md). Eval write-up and scores: [../evals.md](../evals.md).

## Strategy

Tests use mocked AI, MCP and OAuth responses (no live API calls). `conftest.py` points `app.db` at a temporary database per test, lowers the scrypt cost, disables the scheduler, and provides `client`, `signed_in` (a signed-in, unlocked profile that accepted the notice in `device` mode) and `sign_up()` (pass `storage_mode=None` to skip consent, or `"private"`).

`tests/` has one `test_<module>.py` per backend module (`ls tests/` is the coverage list), `tests/js/*.test.js` for the browser helpers (`node --test`), and shared fixtures in `tests/fixtures/`, `tests/mf_fixtures.py` and `tests/login_tool_brokers.py`. `app.main` re-exports `connect_db`, `initialize_db`, `get_session`, `save_session` and `touch_session` for tests.

## CI checks

`.github/workflows/ci.yml` (workflow name `CI`; "Publish image" waits on it) runs in parallel: `test` (compileall, pytest with `--cov=app --cov-fail-under=94`, `node --check`, `node --test`), `ruff` (`ruff check .`), `mypy`, `pip-audit` (`requirements.txt`), `gitleaks` (the pull request's commits; the full history on `main`), `hadolint` (`Dockerfile`) and `image-scan` (builds the image and fails on a fixable HIGH/CRITICAL Trivy finding not in `.trivyignore`), and `e2e`: builds the image with `REVISION` set, runs it (`AUTH_MODE=local`, a generated `APP_MASTER_KEY`, a tmpfs data folder, `APP_ORIGIN` equal to the browser's address) against `e2e/stub_model.py` (an OpenAI-compatible server that streams one fixed answer, with no digits so the number check stays quiet), runs `scripts/smoke.py --require-model` on it, then `e2e/chat_flow.py` (Playwright, Chromium, pinned in `e2e/requirements.txt`): create a profile, save the recovery code, accept the notice, switch profile and unlock with the PIN, ask from the home page and wait for the streamed answer. A failure uploads a screenshot and the page HTML. Locally: start the stub and a container as in the job, then `python e2e/chat_flow.py http://127.0.0.1:<port>` (`--headed` to watch). `e2e/` is outside `tests/`, so plain `pytest` never needs Docker or a browser. `codeql.yml` runs CodeQL for Python, JavaScript and the workflows. Tool versions are pinned in `requirements-dev.txt`, and actions are pinned to commit SHAs. Dependabot keeps both current.

`pyproject.toml` holds the settings. Ruff selects `E W F B S BLE ASYNC` (no `E501`, no formatter yet), and its per-file ignores are a baseline of findings from before adoption. `tests/**` may assert and hold fake secrets. Mypy is strict, through per-module flags (an override's `strict = true` would apply to every module), on the modules that already passed: `amfi`, `backup`, `broker_history`, `credits`, `db`, `goal_planning`, `housekeeping`, `investigation_checks`, `logs`, `mf_ledger`, `number_check`, `page_views`, `plans`, `public_pages`, `tasks`, `tool_results` and `unlock`. It skips the errors of 30 baselined modules (`ignore_errors`) and is lenient elsewhere. Shrink the baselines and raise the coverage floor as the code allows; never widen them to get a change through. How to accept a vulnerability that has no fix: [../development.md](../development.md#checks). Branch protection: [../development.md](../development.md#branch-protection).

## Evals: dataset, script, when to re-run

| Change | Run | Data |
|---|---|---|
| `ROUTER_PROMPT` (also bump `ROUTER_PROMPT_VERSION`) | `python -m scripts.eval_router --provider <p>` | `evals/request_routing.jsonl` |
| Portfolio prompt or `agent_payload()` | `python -m scripts.eval_investigations --provider ollama --runs 3` (`--regrade` re-scores an `--out` file) | `evals/portfolio_change.jsonl` |
| Agent loop, goal tools, task contracts | `python -m scripts.eval_tasks` (scripted); `--provider ollama --runs 3` (live cases) | `evals/agent_tasks.jsonl` |
| Planner, its prompts or budgets | `python -m scripts.eval_tasks --dataset evals/multi_step.jsonl`; live with `--provider ollama --runs 3` | `evals/multi_step.jsonl` |
| General agent, its tools or the guide | `python -m scripts.eval_workflows` (scripted); `--provider ollama --runs 3` live; `--baseline` runs the previous loop | `evals/financial_workflows.jsonl` |
| Local model choice | both of the above with `--provider ollama` | |
| Number checks | `python -m scripts.eval_numbers` | `tests/fixtures/indmoney_sample.py` |

Scripted modes are also run by `tests/test_eval_*.py`. A new eval case needs `expect` (and optionally `live.grade`). Live-case counts, baselines and scores are described under "Answer trace and Activity", "Planned answers" and "General agent" in [agent-and-planner.md](agent-and-planner.md) and in [../evals.md](../evals.md).

## Tests added on main since the split

- `test_chat_stream.py`: progress mapping (identifiers only, no arguments or text, sources, out-of-order results), SSE framing, keepalives, the `answer` / `error` events from a finished response, a cancelled stream never cancelling the answer, refusals keeping status codes, a plain request unchanged
- `tests/js/admin.test.js` (`node --test`): the admin confirmation copy, the sign-out dialog having no field, only the confirm button confirming and the typed name sent as typed
- `tests/js/design.test.js` (`node --test`): a text lint of the CSS, scripts and `index.html`: only Geist fonts, the approved dark and light tokens (same names in both themes, `--line` = `--border`), font sizes on the scale, no uppercase/italic/heavy weights, radii from tokens, no gradients or generic shadows, transitions on motion tokens, the reduced-motion block, `:focus-visible`, no browser dialogs in app scripts, every referenced sprite icon existing in `icons.svg`, inline SVG limited to the allowed marks, and no hex literals in chart code; also the page kit (sections at Home's heading size, borderless surfaces), the public pages' token parity with `app.css` and the admin page's dialog, figures, tables and buttons
