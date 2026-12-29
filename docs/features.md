# Using CA Mode

[← Back to the README](../README.md)

- [Use the agents](#use-the-agents)
- [Daily portfolio snapshots](#daily-portfolio-snapshots)
- [Portfolio change investigations](#portfolio-change-investigations)
- [Activity and the answer trace](#activity-and-the-answer-trace)
- [Goals and saved context](#goals-and-saved-context)
- [Brokers](#brokers)
- [Holdings at other brokers (CAS)](#holdings-at-other-brokers-cas)
- [Index strip](#index-strip)
- [Demo without signing in](#demo-without-signing-in)

## Use the agents

Choose **Finance Agent** for general topics such as budgeting, saving, tax basics, and how financial products work. It never sees your INDmoney account.

Choose **Portfolio Analyzer** for questions about your account and the market. It needs a connected INDmoney account. It uses these tools when INDmoney's MCP server offers them; anything else the server exposes is ignored (`mcp_client.filter_portfolio_tools()`):

| Tool | What it retrieves |
| --- | --- |
| `get_portfolio_snapshot` | Figures computed from the saved daily snapshot: totals, P&L, splits by asset type and broker, concentration, holdings (local) |
| `get_networth_history` | Daily net worth from saved snapshots, up to 365 days (local) |
| `networth_snapshot` | Live portfolio and net-worth summary |
| `networth_allocation_breakdown` | Breakdown for an asset class |
| `networth_holdings` | Holdings for an asset class |
| `lookup_ind_keys` | Resolve stock, index, derivative, and fund names to INDmoney identifiers |
| `get_indian_stocks_ohlc` | Historical OHLC candles for Indian stocks, indices, and derivatives |
| `get_indian_stocks_details` | Indian market prices, analyst data, and news |
| `get_indian_stocks_option_chain` | Option-chain strikes, premiums, open interest, and implied volatility |
| `get_indian_stocks_greeks_history` | Historical option Greeks and volatility measures |
| `user_watchlist` | Indian and US stock watchlists |
| `indian_stocks_sips` | Indian stock SIPs |
| `get_mf_by_category` | Mutual-fund category search and ranking |
| `get_mf_funds_details` | Mutual-fund profiles, returns, benchmarks, and allocations |
| `mf_sips` | Mutual fund SIPs |
| `get_us_stocks_details` | US market prices, analyst data, and news |
| `us_stocks_sips` | US stock SIPs |

For account questions it also has the general analysis tools (`inspect_result`, `calculate`, `option_strategy`, `price_levels`, `date_facts`); see [the general agent](how-it-works.md#the-general-agent-portfolio-analyzer).

For net worth, allocation, holdings, and trends it reads the saved snapshot first and says when it was captured. For live prices, SIPs, watchlists, options, or anything the snapshot lacks, it calls INDmoney live. All INDmoney tools are read-only: CA Mode cannot place trades, change SIPs, move money, or change account settings.

**What the AI model sees:** your messages and recent chat history; for Portfolio Analyzer, also your profile details and the snapshot or INDmoney data needed to answer. With the local model this stays on your computer; with OpenAI or Groq it is sent to that company.

## Daily portfolio snapshots

- Captured right after you connect INDmoney, then every day at 09:00 IST (before the 09:15 market open, so values reflect the previous close).
- The app must be running to capture. If it was closed or the computer was asleep at 09:00, it captures within five minutes of starting or waking. A failed attempt is retried at most once an hour.
- **Refresh snapshot now** in the portfolio card captures one on demand.
- Kept for the retention the profile chose (30, 90, 180, or 365 days; never longer than `SNAPSHOT_RETENTION_DAYS`). **Disconnect** deletes the profile's snapshots.
- Not captured for profiles in private mode or profiles that haven't accepted the current privacy notice.
- The net-worth total is read from INDmoney's `networth_snapshot` result. If it cannot be read, the trend line is hidden and the agent works from the raw snapshot text.

The capture flow is drawn in [How it works](how-it-works.md#the-daily-snapshot).

## Portfolio change investigations

Ask Portfolio Analyzer "Why did my portfolio change?" (or "What changed since 2026-09-01?"), or call `POST /api/investigations`. A fixed, read-only workflow in code, not the model, then runs:

```mermaid
flowchart LR
    Latest["Latest snapshot"] --> Prev{"Earlier snapshot<br/>on or before the baseline?"}
    Prev -->|"none"| Insufficient["insufficient_data<br/>(never 'no change')"]
    Prev -->|"found"| Norm["Normalise both<br/>investigation_math"]
    Norm --> Change["Changes: totals, asset types,<br/>holdings (price vs units)"]
    Change --> Alloc["Allocation"]
    Alloc --> Checks["Consistency checks<br/>investigation_checks"]
    Checks --> Result["Findings: verified only when<br/>every check they depend on passed"]
    Result --> Save[("investigations row<br/>sealed, newest 50")]
    Result --> Model["Model narrates agent_payload()"]
```

1. Loads the latest saved snapshot and the comparable earlier one (the previous saved day, or the snapshot on or before the date you name). With no earlier snapshot it says there is not enough history; it never reports that as "no change".
2. Normalises both (`app/investigation_math.py`): totals, holdings identified by asset type, INDmoney code and broker, duplicates merged, changed codes matched by name, and missing values kept distinct from zero.
3. Calculates the changes in net worth, current value, invested amount and liabilities, each asset type, and each holding (split into the effect of price and of units held), plus asset-type shares of the latest total. Everything uses exact decimals.
4. Runs the consistency checks (`app/investigation_checks.py`): same account scope and currency, freshness, totals that add up, holdings that match INDmoney's per-type totals, holdings missing from one snapshot, which total each percentage is measured against, valid percentages, change arithmetic, and USD kept apart from INR. Each check reports `passed`, `warning`, `failed` or `not_checked` with its evidence. A finding is marked verified only when every check it depends on passed.
5. Saves the run (status, steps with timings, checks and result, sealed with your PIN; the last 50) and returns the findings with their snapshot ids, warnings, limitations and suggested follow-ups.

The answer shows an evidence card with the findings, the change by asset type, the allocation chart, the largest movers, the data checks, the calculations, the source snapshots and the steps. Runs have a 10-second step timeout and a 30-second deadline; a saved-snapshot read is retried once if the database is briefly locked. Investigations report what changed, not why: they never claim a cause such as market news.

## Activity and the answer trace

**Activity** in the sidebar (`#/activity`) lists the saved investigations (newest 50) and saved answer runs with their status, start time, duration, outcome and where they came from, filtered by All, Running, Completed or Failed. Open an investigation to see its evidence card and step timeline, open the chat that ran it, or run a failed or cancelled one again (it only reads saved snapshots, and it never reruns on its own). Open an answer run (`#/activity/answer-<id>`) to see the question, the contract's checks, counts and tokens, and every recorded step. Nothing in CA Mode waits for approval, so there is no approval filter.

Under each answer, *How this answer was made* is a timeline of the request: how it was classified, each model call, and each tool with its arguments and a preview of its output, with durations and statuses. A step that never reported back shows as *Did not finish*, never as completed. Long traces keep the first 3 and last 8 steps with "n steps not shown" between. Tokens, secrets, PINs and PAN numbers are masked before the trace is saved or shown.

The answer streams word by word while the agent shows its progress; the full trace and any charts arrive with the checked answer. Activity reloads from the server on every visit, when the tab regains focus or the network returns, and every few seconds while a run is in progress; an older response never overwrites a newer status.

## Goals and saved context

The **Goals** page keeps up to 10 goals and 50 decisions, sealed with your PIN like your chats.

- **A goal** has a name, a target amount in INR, USD, EUR or GBP, a target date, the savings you have already earmarked, a planned monthly contribution, an optional yearly return you assume, and optional notes. Amounts are never converted or added across currencies.
- **Its plan** is calculated in code (`app/goal_planning.py`, `Decimal`) each time the goal is shown or a question needs it, and never stored: the gap still to save, progress, months left, and for each scenario the projected amount, the shortfall or surplus, and the monthly contribution that would reach the target (rounded up) and how much more that is than planned. The scenarios are no growth, and when you give an assumption, that return and 2 points either side of it. Contributions are made at the start of each month, returns compound monthly, and inflation is added to the target only when you give a rate. Missing details give "missing details" rather than guesses, and a goal with no months left says so.
- **Drafts and horizons.** A goal can be saved as a draft with only a name and finished later. The target can be a date or "in N years", which is converted to a date when you save. Types include financial independence and custom. Optional answers (can the date move, might you need the money early, comfort with ups and downs, how badly a fall would hurt, yearly inflation) feed the suitability check; any you leave out are assumed in the cautious direction and CA Mode asks for them instead of guessing.
- **More in the plan.** Total planned contributions; the target raised by inflation when you give a rate (read as today's money); whether the plan is covered with no growth, depends on your assumed return, or falls short; and, when it is not covered, ways to close the gap (raise the monthly amount, move the date, lower the target, or earmark a lump sum), each tagged "no growth" (plain arithmetic) or "at your X%" (an illustration under your assumption).
- **Which kinds of investment fit** (`app/goal_suitability.py`): fixed rules, not a model, rate six broad categories (liquid and overnight, short-duration debt, conservative hybrid, balanced and multi-asset, large/flexi/index equity, mid and small cap) as allowed, caution or unsuitable from the time to the target date, risk tolerance, capacity for loss, liquidity need and flexibility, and say why. Equity is unsuitable under 36 months, and a fixed goal with low capacity for loss rules out equity at any horizon. This is not advice.
- **Fund figures, dated and sourced, never ranked** (`app/fund_data.py`). "Show fund figures" on a goal card (and Portfolio Analyzer's `get_goal_fund_comparison` tool) fetches INDmoney's listing for each category the goal does not rule out: the largest schemes by assets, shown by name, with expense ratio, 1/3/5-year returns, risk level and benchmark. Every figure shows its source and date: returns are as of the scheme's NAV date, figures older than `FUND_STALE_DAYS` (5) are marked old, and the expense ratio, risk label and benchmark, which INDmoney gives without a date, are shown as undated with the time they were fetched. A missing figure says why (not given, a return of 0, which INDmoney also sends for "no figure", or a period longer than the scheme has existed); it is never shown as zero. Only INDmoney categories that clearly fit one of the six are compared (for example flexi-cap and Nifty 50 index funds count as large/flexi/index equity; aggressive hybrid, multi-cap, sector and credit-risk funds are not compared), and a scheme INDmoney files elsewhere is left out with the reason. INDmoney's ratings and ranks are dropped. Nothing is stored: figures are cached in memory for six hours. This is not advice. The response layout was recorded with `python -m scripts.inspect_indmoney_shapes --funds --labels`. Overlap between holdings needs scheme holdings and is still reported as not assessable.
- **Assign what you hold to goals.** On the Goals page, "Your investments and goals" lists the holdings in your latest snapshot. Give each holding's value to goals in whole percent (the total for a holding cannot pass 100%); each share is valued from the snapshot, rounded down, and counted once. "Earmarked savings" is money not held in assigned holdings. Holdings that are no longer in the snapshot are listed as value unknown and not counted. Rupee holdings count only toward rupee goals. This is bookkeeping: nothing is bought or sold.
- **Decisions** are short notes in your own words (for example "keep six months of expenses in a liquid fund"), optionally dated and linked to a goal.
- **What the assistant can use** on the Goals page lists your profile details, decisions, and the observed data (snapshot and CAS dates) with when each was saved. You can delete any item, or remove all goals, decisions and profile details at once. Chats, snapshots and statements stay.

```mermaid
flowchart LR
    Q["Question"] --> Pick["context.retrieve_context()<br/>keyword rules, no model"]
    Saved[("Goals, decisions,<br/>profile details (sealed)")] --> Pick
    Pick --> Plan["Plans calculated in code<br/>context.with_plan()"]
    Plan --> Prompt["saved_context block:<br/>Confirmed by the user /<br/>Calculated in code"]
    Prompt --> Agent["Either agent"]
    Agent --> Check["Number check accepts<br/>figures from the saved context"]
```

Before each answer, `app/context.py` picks what bears on the question with fixed keyword rules (no model, no vector store). It picks goals named in the question, or all goals when it is about goals or saving for something, plus related decisions and, for risk or allocation questions, your profile details. The earlier turns count only when the question reads as a follow-up. The selection goes into the prompt as "Confirmed by the user" and "Calculated in code" sections, and the answer trace shows a **Use your saved goals and details** step naming each item. CA Mode never saves anything the assistant infers from a chat. Goals saved by earlier versions (inside the profile, with a target year) move to the new store the next time you enter your PIN, with the target date set to 31 December of that year.

## Brokers

Connect any broker you use from **Your profile, Brokers**: INDmoney, Zerodha, FYERS, Kotak Neo, Upstox, Dhan and Groww. INDmoney is one broker in the list like the others, listed first; each row shows the broker's logo on the left, its status, and **Connect**, **Reconnect** or **Disconnect**. Access is read-only, you log in on the broker's own site, and CA Mode never sees your password.

| Broker | How you sign in |
| --- | --- |
| INDmoney | Its OAuth page (the same connection as before; daily net-worth snapshots, fund figures and live prices come from it) |
| Kotak Neo | Enter your 5-character client code (UCC); you get a link and a QR code to scan in the Neo app, then select "I've scanned the QR" |
| Zerodha, FYERS, Upstox, Dhan, Groww | The broker's own OAuth 2.1 sign-in page (CA Mode registers itself with the broker, uses PKCE and keeps the tokens encrypted) |

- **Free plan: up to 2 brokers.** Individual and Team connect any number. A profile that already has more than 2 (for example one an admin moved to Free) keeps them working and cannot add another until it is under the limit; the profile dialog shows "Brokers: 1 of 2" and disables **Connect** at the limit with a link to the plans.
- **Tool panel.** Select a broker's name to see the tools its MCP server exposes. Each is marked **Read-only** (CA Mode may call it), **Not enabled** (not reviewed, never called) or **Blocked** (it changes the account: orders, watchlists, alerts). Order-changing tools are never called, whatever the model asks for.
- **Holdings page.** `#/holdings` has a tab for each connected source, INDmoney first, and an **All** tab with one combined total. A broker's own rows replace INDmoney's rows for that broker (matched by INDmoney's broker label), and INDmoney rows with no real label are matched to the broker's by ISIN, so nothing is counted twice. INDmoney rows labelled with a broker that its own data does not contain are left out and counted in a note. **Refresh from** the broker's tab asks the broker for fresh holdings; without a live login you see the last saved copy marked stale.
- **Reconnect reminder.** A banner on Home and Holdings (and a line in the right rail) appears when a login has ended, or a connected broker's holdings are over a day old. Each connected broker's status is checked at most once an hour on load. INDmoney appears here when its saved token has expired and cannot be refreshed. Dismiss it for the day with the cross.
- **Broker history.** Each successful live fetch is also kept as that day's holdings for the broker, and the scheduler refreshes connected brokers once a day while their login lasts. The portfolio trend then uses a **combined value**: INDmoney's net worth, minus the INDmoney rows a broker's own data replaced, plus each broker's total. A missing figure never counts as zero: a day without one gives no combined value. Logins end daily (Zerodha around 6 AM) or after 12 hours, so some days have no fresh broker data; the last copy within 3 days is carried and marked.
- **Portfolio Analyzer** can read connected brokers with `get_broker_holdings` and call a broker's read-only tools with `call_broker_tool`; it works with only a broker connected and no INDmoney token.

The logos in `frontend/brokers/` are each broker's own site icon, used only to identify the broker in the list. If one fails to load, a letter badge shows instead.

Not done yet: reading each broker's holdings from its real response layout. Zerodha is normalised from Kite's documented layout; FYERS, Kotak, Upstox, Dhan and Groww go through a generic reader that refuses to show a figure it cannot find rather than show zero. `python -m scripts.inspect_broker_shapes` prints a connected broker's layout with every value removed, so the readers can be written from real responses.

## Holdings at other brokers (CAS)

INDmoney may not see every broker you use, and you may not want to connect them all. A **Consolidated Account Statement (CAS)** does: NSDL and CDSL email one each month listing every demat account at every broker, plus mutual fund folios and NPS. CAMS and KFintech statements (mutual funds only) are also accepted.

1. Find the latest CAS email from NSDL or CDSL (or request one on their websites) and save the PDF.
2. In the **Other brokers** card on the right (shown on windows at least 1280px wide), choose the PDF, enter its password (usually your PAN in capital letters), and select **Upload statement**.
3. Ask Portfolio Analyzer, for example "Using my latest CAS statement, list my holdings grouped by broker".

```mermaid
flowchart LR
    PDF["CAS PDF + password"] --> Parse["casparser, in memory, offline"]
    Parse --> Keep["Holdings rows only<br/>INDmoney's layout"]
    Parse -.->|"dropped"| Drop["PDF, password, name, PAN,<br/>address, contacts, DP/client ids"]
    Keep --> Seal[("cas_statements<br/>sealed, newest 12")]
    Seal --> Tool["get_cas_holdings tool<br/>(statement date, never added to INDmoney figures)"]
```

The PDF is read in memory with [`casparser`](https://github.com/codereverser/casparser), offline. Only the holdings are kept (name, ISIN, broker, units, price, value, and cost where the statement gives one), sealed with your PIN like snapshots; the last 12 statements are kept. The PDF, its password, and your name, PAN, address, contact details, and DP/client IDs are never stored. CAS figures are as of the statement date, not live, and overlap INDmoney's, so the agent never adds the two together. Demat statements usually give no purchase cost for shares, so their P&L covers only holdings with a cost.

## Index strip

Every page starts with the prices of NIFTY, SENSEX, BANKNIFTY, MIDCPNIFTY and FINNIFTY and their change since the previous close, refreshed about once a minute while the market is open (`app/market_indices.py`).

- **Source.** Yahoo Finance, an unofficial feed. The strip shows the time of the prices; SENSEX runs about 15 minutes late. When Yahoo fails, the last prices stay for up to a day, then the strip hides.
- **See more** opens a panel with 58 indices: India, US and Americas (S&P 500, NASDAQ 100, Dow Jones...), Asia Pacific, Europe and Indian sectors. Each has its own time, in Indian time, and prices refresh every 5 minutes while the panel is open. GIFT Nifty is not there: Yahoo does not seem to have it.
- For the first minutes after a delayed market opens there is a price but no change: Yahoo has nothing new to compare yet.
- **E** marks an index whose options expire today: NIFTY on Tuesdays, SENSEX on Thursdays, BANKEX on the month's last Thursday, the other NSE ones (with NIFTY NEXT 50) on its last Tuesday, or the trading day before when that is a holiday.
- **Every December**, add the next year's trading holidays to `TRADING_HOLIDAYS`. A year without a list shows no E badges.
- **Before a public release**, check that Yahoo's terms allow this use, or change the source. `MARKET_INDICES_ENABLED=false` turns the strip off.

## Demo without signing in

Open the app with `?demo` (for example `https://<your host>/?demo`) to try it on a made-up investor: no Google account, PIN or INDmoney connection, so it also works inside another site's page. A bar at the top says it is a demo and links to the real sign-in.

`frontend/js/demo.js` answers the app's API calls in the browser from `frontend/demo/data.json`, so nothing reaches the server and nothing is saved. Every page shows the made-up portfolio, goals and four saved chats with their traces. New questions get a fixed reply saying the demo only shows saved answers, and edits (goals, profile, INDmoney) show a message that nothing is saved. Chats started in the demo stay until the tab is reloaded.

`data.json` is recorded from the real server: `scripts/build_demo_data.py` creates the investor in a throwaway database (120 days of snapshots, goals, a decision), answers INDmoney's portfolio tools from those snapshots, asks the configured model the four questions, keeps only answers the number check raised nothing on, and saves every response the app reads. Run it again after changing the API or the pages, or to bring the demo's dates up to date:

```bash
OLLAMA_MODEL=ca-mode python -m scripts.build_demo_data   # a few minutes; read the new answers before committing
```
