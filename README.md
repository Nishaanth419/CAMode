# CA Mode

CA Mode is a local finance assistant with two agents:

- **Finance Agent** answers general finance questions. It never sees your INDmoney account.
- **Portfolio Analyzer** answers questions about your INDmoney account. It reads a saved daily snapshot of your portfolio and calls INDmoney's read-only MCP tools for live data.

It runs its AI model on your computer through [Ollama](https://ollama.com), so your questions and portfolio data never leave it; OpenAI and Groq are optional. Several people can share one computer: each person has a PIN-protected profile with their own chats, INDmoney connection, and daily portfolio snapshots. To open it to other people, switch on [Google sign-in](docs/accounts-and-access.md#open-it-to-other-people-google-sign-in): each person signs in with their own Google account, and their PIN still unlocks their history. Everything is stored in a local SQLite database.

## Features

- A profile per person (name + PIN), with a profile picker and a quick **Switch profile** on a shared computer, or Google sign-in (one Google account per profile, no profile list) where other people can reach the app.
- A privacy notice each profile accepts before use, a choice between saving history on this computer and a private mode that saves no chats or snapshots, plus data export and history clearing.
- Optional profile details (risk appetite, investment horizon, primary goal, monthly investment, age band) that Portfolio Analyzer uses as context.
- Savings goals with projections calculated in code under your own return assumption, suitability rules per investment category, dated fund figures, holdings assigned to goals, and a list of decisions you record.
- A daily INDmoney portfolio snapshot at 09:00 IST, with net worth and a 30-day trend in the portfolio card.
- A general agent for account and market questions (option strategies, hedges, health checks, watchlist scans): the model plans every step, and code checks every call and every figure.
- Portfolio change investigations, run as a fixed workflow in code with consistency checks and an evidence card.
- Answers stream word by word over server-sent events, with live progress steps while the agent works; a closed tab still finishes and saves the answer.
- Chats you can return to, each tied to Finance Agent or Portfolio Analyzer, and an Activity page with every answer's recorded steps.
- Read-only INDmoney access: net worth, allocation, holdings, SIPs, watchlists, stock and fund details, OHLC candles, option chains, and option Greeks. CA Mode cannot trade or move money.
- Charts (bar, donut, line, candlestick) when the data supports them. Candlestick charts are drawn from INDmoney's OHLC data by the app; candles the model typed out are replaced.
- Connect any broker, read-only: INDmoney, Zerodha, FYERS, Kotak Neo, Upstox, Dhan and Groww, each with its logo, a tool panel showing which tools CA Mode may call, a Holdings page with a tab per broker and a combined total that counts nothing twice, a reminder when a login ends, and a combined net-worth trend. The Free plan connects up to 2.
- Logos beside holdings: fund-house images from INDmoney and, with an optional logo.dev key, stock logos, cached on the server and shared by every profile.
- Holdings at other brokers from a CAS statement, parsed offline.
- Mutual-fund returns from a detailed CAS: XIRR per fund and for the portfolio, a comparison with an index benchmark, and capital-gains tax for the financial year with harvesting and long-term dates (Returns page, an XIRR column on Holdings, and a Portfolio Analyzer tool).
- Light and dark themes, and an installable web app (PWA).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.png">
  <img alt="CA Mode system architecture: browser PWA, FastAPI chat route, agent router, LangGraph general agent, language model, read-only INDmoney and broker MCP, answer checks, snapshot scheduler, profile sealing and SQLite" src="docs/images/architecture-light.png">
</picture>

**Interactive version:** [docs/architecture.html](docs/architecture.html) (download and open it in a browser for zoom, search, dark/light themes and source links to each component at the commit it was drawn from).

- **Browser PWA** (`frontend/`) sends `POST /api/chat` asking for server-sent events and shows the draft as it arrives.
- **FastAPI app** (`app/main.py`) checks the profile session, PIN unlock, privacy consent, rate limits and daily cap, gathers saved context and tools, and runs the answer as a background task.
- **Agent router** (`app/agent.py`, `app/router.py`) labels the message with one model call; off-topic and code requests are refused without an answer model call, general finance goes to the previous answer loop, and account questions go to the **general agent** (`app/agent_graph.py`), a LangGraph think → act → check loop.
- **Read-only MCP** (`app/mcp_client.py`, `app/brokers.py`) reaches INDmoney and the connected brokers through an explicit read-tool allowlist.
- **Answer checks** (`_guarded_answer`) replace code output, rebuild charts from tool data and trace every figure before the answer is returned.
- **Profile sealing** (`app/sealing.py`) seals chats, runs and snapshots with the profile's public key before they reach **SQLite**; the **snapshot scheduler** (`app/snapshots.py`) captures holdings at 09:00 IST and seals them without needing the PIN.

A chat question goes through these stages:

```mermaid
flowchart LR
    Q["POST /api/chat"] --> Gates["Profile, PIN unlock,<br/>consent, limits"]
    Gates --> Route["Classify:<br/>off-topic / code /<br/>general / account"]
    Route -->|"account data,<br/>Portfolio Analyzer"| Graph["General agent<br/>think → act → check → finish"]
    Route -->|"general finance"| Loop["Answer loop<br/>(goal tools when relevant)"]
    Route -->|"off-topic / code"| Refuse["Refused, no model call"]
    Graph --> Guard["Answer checks:<br/>no code, charts from data,<br/>every figure traced"]
    Loop --> Guard
    Guard --> Save["Saved run + chat<br/>answer streamed with its trace"]
```

The step-by-step flow, with every check and limit, is in [How it works](docs/how-it-works.md).

## Quick start

**You need:**

- Docker Desktop, or Python 3.12, 3.13 or 3.14 (the pinned packages do not install on 3.15 yet)
- [Ollama](https://ollama.com/download), with about 13 GB of disk and 16 GB of memory for the local model (or an OpenAI or Groq API key instead)
- An INDmoney account, only for Portfolio Analyzer

**1. Get the code and create your settings file**

```bash
git clone https://github.com/Nishaanth419/CAMode.git
cd CAMode
cp .env.example .env
```

**2. Set up a model**

With Ollama running, download the model and build CA Mode's version of it. `.env` already points at it:

```bash
ollama pull gpt-oss:20b
ollama create ca-mode -f ollama/Modelfile
```

To use a cloud model instead, skip those commands and edit `.env`: clear the model name so the line reads `OLLAMA_MODEL=`, set `AI_PROVIDER` to `openai` or `groq`, and fill in `OPENAI_API_KEY` or `GROQ_API_KEY`. Your questions, and any portfolio data used to answer them, are then sent to that provider.

**3. Start the app, with Docker or Python**

With Docker:

```bash
docker compose up --build -d
```

With Python (if `python3 --version` shows 3.15, use `python3.14` in the first command):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn --env-file .env app.main:app --host 127.0.0.1 --port 8003
```

**4. Open [http://localhost:8003](http://localhost:8003)**

Create a profile with a PIN, write down the recovery code (it is shown once, and is the only way back into your saved history if you forget the PIN), and accept the privacy notice. Connect INDmoney to use Portfolio Analyzer.

To look around first, open [http://localhost:8003/?demo](http://localhost:8003/?demo): it shows a made-up portfolio with recorded answers and needs no sign-in.

Every setting, a smaller model for Macs with less memory, and upgrade steps are in [Setup and first run](docs/setup.md). If something fails, see [Troubleshooting](docs/development.md#troubleshooting).

## Documentation

| Page | What it covers |
| --- | --- |
| [Setup and first run](docs/setup.md) | Requirements, every environment variable, the local model and how it was chosen, running with Docker or Python, first run, upgrading |
| [How it works](docs/how-it-works.md) | The chat request end to end, request routing, which agent path answers, the general agent graph, the previous loop and planned answers, answer checks, task contracts, how numbers are computed, the daily snapshot |
| [Using CA Mode](docs/features.md) | The agents and their tools, daily snapshots, portfolio change investigations, Activity and the answer trace, goals and saved context, CAS statements |
| [Hosting](docs/hosting.md) | A team server with the model on your Mac: Tailscale, Cloudflare Tunnel and Access (exact setup), Caddy without Cloudflare, client IPs behind the proxy, backups, automatic updates |
| [Accounts, admin, plans and limits](docs/accounts-and-access.md) | Profiles and PINs, Google sign-in, the admin page, plans and pricing, daily caps, rate limits and Turnstile |
| [Privacy and data](docs/privacy-and-data.md) | What is stored and how it is protected, consent and storage modes, the full database reference, backups |
| [API](docs/api.md) | Every route and its access rules |
| [Measuring the answers](docs/evals.md) | The eval scripts, how they grade, and the recorded baselines |
| [Development](docs/development.md) | Checks, troubleshooting, project structure |
| [Future enhancements](docs/future-enhancements.md) | Proposed next steps, each tied to a known gap |

## Where Cloudflare comes in

Cloudflare is used only when CA Mode is hosted on a server, never on one computer. In `deploy/docker-compose.tunnel.yml`, a `cloudflared` container opens an outbound tunnel, so the server opens no ports, and Cloudflare Access asks for a team login before any request reaches the app at `http://app:8080`. Setting `TRUSTED_PROXY=cloudflare` makes rate limits read each visitor's address from `CF-Connecting-IP`. Turnstile, an optional bot check on sign-up, is a separate Cloudflare product. Without a domain on Cloudflare, Caddy serves the app on ports 80 and 443 instead; the current hosted copy works that way. The exact steps are in [Hosting](docs/hosting.md#3a-cloudflare-tunnel-and-access).

```mermaid
flowchart LR
    Browser -->|"HTTPS + team login"| CF["Cloudflare Access + Tunnel"]
    CF -->|"cloudflared → app:8080"| App["Server: app + SQLite + snapshots"]
    App -->|"Tailscale"| Mac["Your Mac: Ollama"]
    App --> IND["INDmoney"]
```
