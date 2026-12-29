# Index ticker implementation plan

**Goal:** a strip of five live Indian indices at the top of every page.
**Spec:** `docs/superpowers/specs/2026-12-29-index-ticker-design.md`

## Constraints

- Missing is never zero. Money maths is `Decimal`. Tests never call live services.
- No inline handlers, tokens only in CSS, bump `?v=` and `CACHE_NAME`.
- Bump `POLICY_VERSION`: the notice gains the Yahoo request (same as when mfapi.in was added).

## Tasks

- [x] **1. Price feed** (`app/market_indices.py`, `tests/test_market_indices.py`)
  - `parse_quote(payload) -> Quote | None`, `expires_on(index, day) -> bool`, `is_trading_day(day) -> bool`, `async snapshot(now, fetch=None) -> dict`, `reset_state()`.
  - Tests: change and percent from the previous close; missing price or previous close is `None`; one fetch for many callers; failure keeps the last prices and waits 5 minutes; prices over a day old are dropped; expiry on 29 Dec 2026, on holiday shifts (25 Jan, 13 Apr 2027), and no badge in 2028.
- [x] **2. Route** (`app/main.py`): `GET /api/market/indices`; 401 signed out; does not extend the unlock timer.
- [x] **3. Strip** (`frontend/js/ticker.js`, `finance.js`, `index.html`, `app.css`, `sw.js`, `tests/js/finance.test.js`, `tests/js/ticker.test.js`)
  - `indexFigure(row)`, `indexCaption(payload, now)`.
- [x] **4. Demo, notice, docs** (`frontend/demo/data.json`, `scripts/build_demo_data.py`, `app/privacy.py`, `docs/`, `.env.example`).
- [x] **5. Check**: full Python and JS suites, code review, browser on desktop, phone, light, dark, demo and feed failure.

## Review focus

- Feed refused (429) or slow: the page must not wait on it or lose its last prices.
- Before the open, after the close, weekends and holidays: the time shown must be the price's own time.
- Falls and unchanged indices: minus sign, neutral colour.
- Session ends or locks while polling: no repeated 401s, no kept-alive unlock.
- Narrow phones: only the strip scrolls sideways, not the page.
