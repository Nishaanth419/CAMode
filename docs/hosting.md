# Host on a server

[← Back to the README](../README.md)

For a small team: the app, its database and the daily snapshot job run on a cheap Linux server, and answers come from an AI company's API: [OpenRouter](https://openrouter.ai) (`openai/gpt-oss-120b`, only on hosts that keep no prompts), with OpenAI as the backup when OpenRouter fails. For development the answers can instead come from Ollama on your Mac, joined to the server by [Tailscale](https://tailscale.com), a private, encrypted network ([1. On the Mac](#1-on-the-mac-ollama-development-only)). The site reaches the internet in one of two ways:

| | Cloudflare Tunnel + Access (`deploy/docker-compose.tunnel.yml`) | Caddy (`deploy/docker-compose.caddy.yml`) |
| --- | --- | --- |
| Needs | A domain on Cloudflare | Nothing: a domain or `<ip-with-dashes>.sslip.io` |
| Ports open on the server | None (cloudflared dials out) | TCP 80, 443 and UDP 443 |
| Who can open the site | Only people Cloudflare Access lets in (team login) | Anyone on the internet |
| Sign-in | `local` (profile picker) is acceptable behind Access; `google` recommended | `AUTH_MODE=google` required |
| `COMPOSE_FILE` in `deploy/.env` | `docker-compose.yml:docker-compose.image.yml:docker-compose.tunnel.yml` | `docker-compose.yml:docker-compose.image.yml:docker-compose.caddy.yml` |
| `TRUSTED_PROXY` | `cloudflare` | `caddy` |
| TLS certificate | Cloudflare's | Let's Encrypt, kept in `/srv/ca-mode/caddy` |

The current hosted copy (`129-225-97-229.sslip.io`, on Oracle Cloud) uses Caddy.

- [Overall layout](#overall-layout)
- [1. On the Mac (Ollama, development only)](#1-on-the-mac-ollama-development-only)
- [2. On the server](#2-on-the-server)
- [3a. Cloudflare Tunnel and Access](#3a-cloudflare-tunnel-and-access)
- [3b. Without a domain or Cloudflare: Caddy](#3b-without-a-domain-or-cloudflare-caddy)
- [Client addresses behind the proxy](#client-addresses-behind-the-proxy)
- [Backups and the master key](#backups-and-the-master-key)
- [Automatic updates](#automatic-updates)
- [Logs, restarts and monitoring](#logs-restarts-and-monitoring)
- [Upgrading an existing server](#upgrading-an-existing-server)

## Overall layout

```mermaid
flowchart LR
    Browser["Browser"] -->|"HTTPS"| Edge{"Way in"}
    Edge -->|"Option A"| CF["Cloudflare edge<br/>Access: team login"]
    CF -->|"outbound tunnel<br/>opened by cloudflared"| Tunnel["tunnel container<br/>cloudflare/cloudflared:2025.8.1"]
    Edge -->|"Option B"| Caddy["caddy container<br/>ports 80/443, Let's Encrypt"]
    Tunnel -->|"http://app:8080"| App["app container<br/>FastAPI + SQLite + scheduler"]
    Caddy -->|"reverse_proxy app:8080"| App
    App -->|"HTTPS"| AI["OpenRouter API<br/>backup: OpenAI API"]
    App -.->|"development only: Tailscale<br/>ollama.internal:11434"| Mac["Your Mac<br/>Ollama (ca-mode)"]
    App -->|"HTTPS"| IND["INDmoney MCP + OAuth"]
    App --> Vol[("/srv/ca-mode<br/>data, key, backups")]
```

When the AI provider is down, a model call that gets 429/502/503/504 or times out is sent once more (a timeout only when there would still be time to fail over), then the answer is written by `AI_FALLBACK_PROVIDER`; the answer's trace names both. A provider that keeps the connection open without answering is only cut off by the answer's time budget, which ends the chat instead of failing over. If both are down, sign-in, the portfolio pages, calculators and daily snapshots keep working and chat answers say the model is unavailable. A server with 1 vCPU and 2 GB of memory is enough (about €5–10 a month). Tailscale's and Cloudflare Access's free plans cover a small team.

## 1. On the Mac (Ollama, development only)

Skip this with an API provider (`AI_PROVIDER=openrouter`, the default in `app.env.example`). Only a copy that answers with Ollama on your Mac needs it, and its privacy notice must then say so. Install Tailscale and sign in, then share Ollama with your tailnet only (Ollama itself keeps listening on `localhost`):

```bash
tailscale serve --bg --tcp 11434 tcp://localhost:11434
tailscale ip -4    # note this address
```

Keep Ollama opening at login, and stop the Mac sleeping on power (System Settings → Battery → Options → *Prevent automatic sleeping on power adapter when the display is off*; a closed MacBook still sleeps unless it has an external display).

## 2. On the server

Install Docker. With Ollama on the Mac, also install Tailscale (`curl -fsSL https://tailscale.com/install.sh | sh`, then `sudo tailscale up` with the same account) and check that the Mac answers. Ollama bound to loopback refuses requests addressed to a Tailscale name or IP (HTTP 403), hence the `Host` header:

```bash
curl -H "Host: ollama.internal:11434" http://<mac-tailscale-ip>:11434/api/version
```

The app uses the same trick: `deploy/docker-compose.yml` maps `ollama.internal` to `MAC_TAILSCALE_IP` with `extra_hosts` and sets `OLLAMA_BASE_URL=http://ollama.internal:11434/v1`.

Get the code and the two settings files:

```bash
git clone <this repository> ca-mode && cd ca-mode/deploy
cp .env.example .env              # read by Docker Compose and update.sh
cp app.env.example app.env        # the app's own settings
sudo mkdir -p /srv/ca-mode/data /srv/ca-mode/key /srv/ca-mode/backups
# The app runs as uid 10001 inside the container, so its folders must belong to that user:
sudo chown -R 10001:10001 /srv/ca-mode/data /srv/ca-mode/key /srv/ca-mode/backups
sudo chmod 700 /srv/ca-mode/data /srv/ca-mode/key /srv/ca-mode/backups
```

`deploy/docker-compose.yml` starts only the app. The way in comes from a second file, picked with `COMPOSE_FILE` in `deploy/.env` (Compose reads it there, so a bare `docker compose up -d` in `deploy/` starts exactly that set):

| `COMPOSE_FILE` | Runs |
| --- | --- |
| `docker-compose.yml:docker-compose.caddy.yml` | app built from this checkout + Caddy |
| `docker-compose.yml:docker-compose.tunnel.yml` | app built from this checkout + Cloudflare Tunnel |
| add `:docker-compose.image.yml` after `docker-compose.yml` | the published image instead of a local build ([Automatic updates](#automatic-updates)) |

| File | Variable | Value |
| --- | --- | --- |
| `deploy/.env` | `COMPOSE_FILE` | the files to run (above) |
| `deploy/.env` | `MAC_TAILSCALE_IP` | the Mac's `tailscale ip -4`; only with Ollama on the Mac |
| `deploy/.env` | `CLOUDFLARE_TUNNEL_TOKEN` | the tunnel token (option A) |
| `deploy/.env` | `SITE_ADDRESS` | the site's host name (option B) |
| `deploy/.env` | `CA_MODE_HOME` | `/srv/ca-mode` (database, key, backups, Caddy data) |
| `deploy/app.env` | `APP_ORIGIN` | `https://<your host>`; INDmoney redirects to `<APP_ORIGIN>/auth/indmoney/callback`, Google to `<APP_ORIGIN>/auth/google/callback` |
| `deploy/app.env` | `TRUSTED_PROXY` | `cloudflare` or `caddy` (`app.env.example` has `caddy`) |
| `deploy/app.env` | `AI_PROVIDER`, `AI_FALLBACK_PROVIDER` | `openrouter`, `openai` |
| `deploy/app.env` | `OPENROUTER_API_KEY`, `OPENAI_API_KEY` | keys from [openrouter.ai/keys](https://openrouter.ai/keys) and [platform.openai.com](https://platform.openai.com/api-keys); keep credits on OpenRouter (out of credits is HTTP 402, and answers move to OpenAI) |
| `deploy/app.env` | `OPENROUTER_MODEL`, `OPENAI_MODEL` | `openai/gpt-oss-120b`, `gpt-5.4-mini` |
| `deploy/app.env` | `DAILY_QUESTION_LIMIT`, `ADMIN_EMAILS`, `PRICING_CONTACT_EMAIL` | see [Accounts and access](accounts-and-access.md) |

Compose mounts `/srv/ca-mode/data` as `/app/.data`, `/srv/ca-mode/key` as `/run/ca-mode` (the master key) and `/srv/ca-mode/backups` as `/backups`. A healthcheck calls `/healthz` every 30 seconds.

The container runs one uvicorn worker as user `camode` (uid 10001), from a `python:3.12-slim` base pinned by digest in the `Dockerfile`. One worker is a rule, not a default: unlocked history keys, rate limits, private-mode chats, the model queue and the one-answer-at-a-time guard live in that process's memory, so the app takes an exclusive lock on `/app/.data/app.lock` at start and a second process (`--workers 2`, a second container on the same folder) refuses to start. (Docker Desktop's macOS file sharing does not always honour that lock on a freshly created folder; a Linux server's disk does.)

## 3a. Cloudflare Tunnel and Access

The tunnel is a `cloudflared` container next to the app. It opens an outbound connection to Cloudflare, and Cloudflare forwards requests for your host name down that connection. The app publishes no ports, so the only way to it is through Cloudflare, and Cloudflare Access asks for a team login before a request is forwarded.

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant A as Cloudflare Access
    participant E as Cloudflare edge
    participant C as cloudflared (tunnel)
    participant P as app:8080

    C->>E: outbound connection with TUNNEL_TOKEN (at start)
    B->>A: GET https://camode.example.com/
    A-->>B: team login (one-time PIN, Google, ...)
    B->>A: signed in, CF_Authorization cookie
    A->>E: allowed by the Access policy
    E->>C: request over the tunnel
    C->>P: http://app:8080/ with CF-Connecting-IP
    P-->>C: response
    C-->>B: response via Cloudflare
```

**In Cloudflare** (your domain must use Cloudflare DNS):

1. **Create the tunnel.** Zero Trust → Networks → Tunnels → *Create a tunnel* → *Cloudflared*. Name it (for example `ca-mode`). On the install screen pick *Docker* and copy the token after `--token` into `CLOUDFLARE_TUNNEL_TOKEN` in `deploy/.env`. You don't run Cloudflare's command: Compose runs the container.
2. **Add a public hostname** on the tunnel: subdomain `camode`, domain `example.com`, service type **HTTP**, URL **`app:8080`**. `app` is the Compose service name, reachable from the `tunnel` container on the Compose network. Cloudflare creates the DNS record.
3. **Protect it with Access.** Zero Trust → Access → Applications → *Add an application* → *Self-hosted*. Use the same host name, and add a policy with action *Allow* that includes your team (for example *Emails ending in* `@yourcompany.com`, or a list of emails). Set the **session duration to 1 month**: when an Access session expires, the open app's API requests fail until the page is reloaded.
4. **Optional: lock the admin page.** Add a second Access application for path `camode.example.com/admin*` allowing only your email.

**On the server**, in `deploy/`:

```bash
# deploy/app.env
APP_ORIGIN=https://camode.example.com
TRUSTED_PROXY=cloudflare

# deploy/.env
COMPOSE_FILE=docker-compose.yml:docker-compose.tunnel.yml

docker compose up -d --build        # starts app and tunnel
docker compose logs -f tunnel       # "Registered tunnel connection" when it is up
```

What the Compose file runs (`deploy/docker-compose.tunnel.yml`):

```yaml
tunnel:
  image: cloudflare/cloudflared:2025.8.1    # pinned; the image updates only when this line changes
  restart: unless-stopped
  command: tunnel --no-autoupdate run
  environment:
    TUNNEL_TOKEN: ${CLOUDFLARE_TUNNEL_TOKEN}
  depends_on: [app]
```

Things to know:

- **OAuth callbacks go through the tunnel too.** INDmoney and Google redirect the browser to `APP_ORIGIN`, and the browser already holds the Access cookie, so nothing extra is needed. Add `https://camode.example.com/auth/google/callback` to the Google client's redirect URIs if you use Google sign-in or the admin page.
- **Access is what makes the profile picker acceptable.** In `local` mode the picker lists every profile to anyone who opens the site, and the PIN is a lock, not network-grade sign-in. Keep Access in front, or switch to `AUTH_MODE=google`. With `AUTH_MODE=local` and an `https://` `APP_ORIGIN` the app refuses to start unless `BEHIND_ACCESS=true` is set, so a copy without Access cannot open the picker to the internet by mistake.
- **Turnstile** (`TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET_KEY`) is a separate Cloudflare product (bot check on sign-up), not part of the tunnel. See [Limits for a shared copy](accounts-and-access.md#limits-for-a-shared-copy).
- **The server opens no ports.** You can close everything inbound except SSH (or only allow SSH over Tailscale).

## 3b. Without a domain or Cloudflare: Caddy

Caddy serves the app over HTTPS on the server's own ports, with a free Let's Encrypt certificate for a domain pointing at the server or for `<ip-with-dashes>.sslip.io` (a free DNS name that points at that IP, e.g. `129-225-97-229.sslip.io`). The site is then public with no Cloudflare Access in front, so use it only with `AUTH_MODE=google` (the app refuses to start in `local` mode there). Prefer a domain you own over `sslip.io`: every `*.sslip.io` name counts as the same site, so cookies and requests from someone else's `sslip.io` page are not treated as cross-site by the browser; the app's same-origin check and `__Host-` cookies block that, but your own domain removes the shared neighbourhood. Open TCP 80 and 443 (and UDP 443) to the internet in the cloud firewall, then:

```bash
# in deploy/.env
SITE_ADDRESS=129-225-97-229.sslip.io
COMPOSE_FILE=docker-compose.yml:docker-compose.caddy.yml
# app.env: APP_ORIGIN=https://129-225-97-229.sslip.io and TRUSTED_PROXY=caddy
docker compose up -d --build
```

The `Caddyfile` compresses responses, sets `Strict-Transport-Security` and proxies to `app:8080`. Only `app` and `caddy` are started: the tunnel lives in its own file, so it never starts unless `COMPOSE_FILE` names it. Add `https://<SITE_ADDRESS>/auth/google/callback` as a redirect URI on the Google client. The address changes with the server's IP, so keep the IP (on Oracle Cloud an ephemeral public IP lasts as long as the instance; a reserved IP survives re-creating it).

## Client addresses behind the proxy

Rate limits and Turnstile need each visitor's address, but every request reaches the app from the proxy container. `limits.client_address()` reads it from the proxy:

```mermaid
flowchart TD
    Req["Request"] --> P{"TRUSTED_PROXY"}
    P -->|"cloudflare"| CFIP["CF-Connecting-IP header"]
    P -->|"caddy"| XFF["last X-Forwarded-For entry<br/>(the address Caddy saw)"]
    P -->|"unset"| Peer["TCP peer address"]
    CFIP --> Valid{"a valid IP?"}
    XFF --> Valid
    Valid -->|"yes"| Key["rate-limit key<br/>(IPv6 grouped by /64)"]
    Valid -->|"no"| Peer
    Peer --> Key
```

Set `TRUSTED_PROXY` only when the app cannot be reached except through that proxy (the hosted Compose file publishes no app port). Otherwise anyone could send the header and choose their own address. Without it, everyone behind the tunnel shares one per-IP limit.

## Backups and the master key

Two kinds of backup share `/srv/ca-mode/backups`: the daily ones the app makes by itself (`codemode-<time>.sqlite3`, the newest `BACKUP_KEEP`, 14, kept) and manual ones (`codemode-<time>-manual.sqlite3`: `scripts.backup now`, every deploy by `update.sh`, the admin page's *Back up now*; the newest `BACKUP_MANUAL_KEEP`, 5, kept). Each kind is pruned on its own, so manual copies can never push the daily restore points out. Profiles cannot start backups on a hosted copy: `POST /api/backups` is only offered with `AUTH_MODE=local` and a localhost (or unset) `APP_ORIGIN`, or with `BACKUPS_IN_APP=true`, never with an admin page, and is rate limited (3 an hour per profile).

The master key is created in `/srv/ca-mode/key` on first start; keep a copy somewhere safe, away from the backups. It is only created while the database holds nothing encrypted: if the key file is missing (the volume not mounted, the file deleted) but the database has encrypted tokens, the app refuses to start and names the file, rather than making a new key that cannot read them. Restore the file, or set `APP_MASTER_KEY_FILE` to it. Daily backups go to `/srv/ca-mode/backups`, on the same disk, so also copy them off the server. `deploy/pull-backups.sh` does that from the Mac over Tailscale: `sh deploy/pull-backups.sh --install` schedules it with launchd (09:30, 21:30 and at login), copies new backups to `~/ca-mode-backups/server/`, checks the newest with SQLite's integrity check, keeps the newest 30 and shows a notification when a copy fails (log: `~/ca-mode-backups/server/pull.log`; `CA_MODE_BACKUP_HOST` defaults to this project's server). A backup is only readable with the master key, so keep a copy of `/srv/ca-mode/key/master.key` on the Mac too, apart from the backups.

To update by hand without the published image (no `docker-compose.image.yml` in `COMPOSE_FILE`): `git pull && docker compose up -d --build` (everyone enters their PIN again after a restart). With the image, let `update.sh` do it.

**Moving your existing data (optional).** On the Mac, run `python -m scripts.backup now` and stop the local app for good: two copies would both refresh the same INDmoney tokens. Before the server's first start, copy the backup file to `/srv/ca-mode/data/codemode.sqlite3` and `~/.config/ca-mode/master.key` to `/srv/ca-mode/key/master.key`. Otherwise everyone creates a profile on the server and connects INDmoney again.

## Automatic updates

Instead of building on the server, the server can run the image GitHub builds from `main`:

```mermaid
flowchart TD
    Push["Push to main"] --> CI["CI workflow passes"]
    CI --> Publish["Publish image workflow<br/>.github/workflows/deploy.yml<br/>amd64 + arm64"]
    Publish --> GHCR[("ghcr.io/&lt;owner&gt;/&lt;repo&gt;:main<br/>and :sha-&lt;commit&gt;")]
    Timer["ca-mode-update.timer<br/>every 5 min"] --> Pull["update.sh: docker pull"]
    GHCR -.-> Pull
    Pull --> Same{"Same as running<br/>or marked bad?"}
    Same -->|"yes"| Stop["Nothing to do"]
    Same -->|"no"| Backup["scripts.backup now<br/>tag running as ca-mode:previous"]
    Backup --> Up["tag the new image ca-mode:current<br/>docker compose up -d app"]
    Up --> Health{"healthy within 2 min?"}
    Health -->|"yes"| Done["Keep it, prune old images"]
    Health -->|"no"| Roll["tag ca-mode:previous as ca-mode:current, restart<br/>remember the image in /srv/ca-mode/update/bad"]
    Roll --> Alert["ca-mode-update-failed.service<br/>journal + CA_MODE_ALERT_URL"]
```

1. **GitHub publishes the image.** After CI passes on a push to `main`, the "Publish image" workflow (`.github/workflows/deploy.yml`, actions pinned to SHAs) builds the image for x86 and Arm, publishes it as `ghcr.io/<owner>/<repo>:sha-<commit>`, and then points `:main` at it, but only while that commit is still the head of `main` (checked before and after the build). A run for an older commit, finishing late or re-run, never moves `:main` back, so the server is never downgraded. The first time, make the package public on GitHub (your profile → Packages → the package → Package settings → Change visibility), so the server can pull it without a token. GitHub never connects to the server.
2. **The server picks it up.** `deploy/update.sh` pulls the image, and when it differs from the running one, backs up the database, tags it `ca-mode:current`, restarts the app on it and waits up to 2 minutes for it to be healthy. If it is not, it tags the previous image `ca-mode:current` again, restarts on it and skips the failed image from then on. `docker-compose.image.yml` always runs `ca-mode:current`, so that tag is the state the script and Compose share: a later plain `docker compose up -d` (after editing `app.env`, say) keeps the image the script deployed or went back to, never the one that failed. If the failed image is somehow running again, the next check goes back to the previous one. The script works in `CA_MODE_DEPLOY_DIR` (default `/srv/ca-mode/app`, the folder holding the Compose files and `.env`). A timer runs it every 5 minutes, and a failed run starts `ca-mode-update-failed.service`, which writes an error to the journal and, when `CA_MODE_ALERT_URL` is set in `deploy/.env`, POSTs a one-line alert there (an [ntfy.sh](https://ntfy.sh) topic works):

   ```bash
   # in deploy/.env
   COMPOSE_FILE=docker-compose.yml:docker-compose.image.yml:docker-compose.caddy.yml   # or :docker-compose.tunnel.yml
   sudo install -m 755 update.sh /usr/local/bin/ca-mode-update
   sudo install -m 644 ca-mode-update.service ca-mode-update-failed.service ca-mode-update.timer /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now ca-mode-update.timer
   sudo /usr/local/bin/ca-mode-update  # the first run tags ca-mode:current; Compose needs it before `up`
   journalctl -u ca-mode-update -f     # what each check did
   ```

A change on `main` is live about 5 to 10 minutes after CI passes; other branches and pull requests never deploy. Each update restarts the app, so everyone signed in enters their PIN again. `CA_MODE_IMAGE` in `deploy/.env` (or the environment, which wins) picks another image, for example a `:sha-<commit>` tag to stay on one version; `update.sh` reads it from `.env` itself. To leave a failed image behind for good, fix it on `main`; to try it again anyway, delete `/srv/ca-mode/update/bad`. Updates replace only the `app` container; the `tunnel` and `caddy` images change only when their pinned tags in the Compose files change.

The health check that decides a rollback is `/healthz`: it answers whenever the process serves requests, so a sleeping Mac or an AI provider outage never rolls a deploy back. `/readyz` (the database, and Ollama when it is the provider) is for monitoring, below.

## Logs, restarts and monitoring

- **Log size.** Every service logs through Docker's `json-file` driver with rotation (`max-size: 10m`, `max-file: 5`), so logs stay under about 50 MB per container on the small disk.
- **Fields on every line.** Log lines are `LEVEL:logger:message` followed by their fields as `key=value` (`app/logs.py`), so `admin_*` lines name the admin (`admin=owner@example.com user_id=…`) and failures carry their `user_id`, broker or error type. `docker compose logs app | grep admin_` is the admin audit trail.
- **What the access log keeps.** uvicorn's request log drops query strings (OAuth callbacks carry one-time `code` and `state` values there) and leaves out `/healthz` and `/readyz`, which the healthcheck calls every 30 seconds (`app/logs.py`).
- **Restarts.** On a deploy, uvicorn stops taking new requests and gives those in flight `GRACEFUL_SHUTDOWN_SECONDS` (90) to finish; Compose's `stop_grace_period` (100 s) is a little longer, so Docker only kills a request that outlives that. A chat cut off that way still gives its daily question back: each counted question is also a `question_reservations` row until its answer is saved or fails, and the app releases every leftover reservation when it starts (and any older than 15 minutes on each scheduler tick).

- **Monitoring.** `GET /readyz` checks a database query and, when `AI_PROVIDER=ollama`, Ollama's `/api/tags` (3-second limit), and returns `503` when either fails. It does not call an API provider (that would spend credits); watch for `model_call_retry` and `provider_failover` in the logs instead, and keep an eye on OpenRouter's credit balance. Point an external uptime monitor at `https://<host>/readyz` to hear about a broken database (or a sleeping Mac); never use it to restart the app (Docker's healthcheck and `update.sh` use `/healthz`, which a sleeping Mac does not fail). The admin page shows the last successful model answer, the model queue and the latest backup.
- **The model queue and time budget.** Each provider has its own queue: at most `MODEL_CONCURRENCY_OPENROUTER` / `MODEL_CONCURRENCY_OPENAI` / `MODEL_CONCURRENCY_GROQ` (default 4) calls run at once, and for Ollama `MODEL_CONCURRENCY` (set it to the Mac's `OLLAMA_NUM_PARALLEL`). Keep the numbers under the provider's rate limit. A call answered 429/502/503/504, or one that times out, is sent once more (after `Retry-After` when it fits the answer's time budget), logged as `model_call_retry` and shown in the answer's trace. After that, an outage, an out-of-credits or refused key, or a provider that is not set up moves the answer to `AI_FALLBACK_PROVIDER` (`provider_failover`); a refusal or a busy queue never does. A new question waits up to `MODEL_QUEUE_SECONDS` (20) for a slot, then gets `503` with `Retry-After` and the chat says the assistant is busy; an answer already under way keeps waiting for its next slot. Each profile has one answer in flight at a time (`429 chatInFlight` otherwise). A whole answer has `CHAT_DEADLINE_SECONDS` (240), then `504`. Answers stream their progress and send a keepalive every 15 seconds, so Cloudflare's 100-second limit on a silent request does not apply and the default stays 240 (streamed answers also work behind Caddy with no change). A client that does not ask for a stream (no `Accept: text/event-stream`) still gets one silent response, which Cloudflare cuts off at 100 seconds; the app then re-reads the saved answer for up to 270 seconds.

## Capacity (load test)

Measured on 2026-12-03 with `loadtest/` ([how to run it](../loadtest/README.md)): the image under `docker run --memory=1g` with a stub model in place of OpenRouter, so the numbers show CA Mode's own limits, not the provider's. Each simulated person signs in, asks the Finance Agent one streamed question at a time (two model calls: the router and the answer) and pauses 2 to 6 seconds; the default settings were used (`MODEL_CONCURRENCY_OPENROUTER=4`, `MODEL_QUEUE_SECONDS=20`, `CHAT_DEADLINE_SECONDS=240`). Each row is the steady part of a two-minute step:

| Model time per answer | People asking | Answers a minute | Answer p50 / p95 | Busy (`modelBusy`) |
| --- | --- | --- | --- | --- |
| 4.5 s | 5 | 36 | 4.3 / 5.5 s | none |
| 4.5 s | 10 | 52 (the 4 slots are full) | 6.8 / 8.4 s | none |
| 4.5 s | 20 | 45 | 12.6 / 19.9 s | none |
| 4.5 s | 30 | 40 | 22.3 / 28.5 s | none |
| 4.5 s | 40 | 41 | 31.9 / 38.3 s | 11 of 82 (13%) |
| 8.5 s | 5 | 23 | 8.0 / 8.8 s | none |
| 8.5 s | 10 | 27 (full) | 15.5 / 18.0 s | none |
| 8.5 s | 15 | 27 | 25.9 / 28.0 s | none |
| 8.5 s | 20 | 25 | 31.2 / 36.3 s | 9 of 62 (15%) |
| 8.5 s | 30 | 22 | 39.3 / 53.2 s | 32 of 82 (39%) |
| 8.5 s, 8 slots | 20 | 49 | 9.5 / 17.1 s | none |
| 8.5 s, 8 slots | 30 | 47 | 24.3 / 30.4 s | none |

- **Where it stops.** The model slots are the limit: answers a minute stop growing once the slots are full (4 slots ÷ seconds per answer), answers then wait in the queue, and `modelBusy` starts when the wait passes `MODEL_QUEUE_SECONDS`, at about `MODEL_CONCURRENCY × (1 + MODEL_QUEUE_SECONDS ÷ seconds per answer)` questions in flight at once (about 22 for 4.5-second answers, 13 for 8.5-second ones). People reading answers between questions ask far less often than the test's 2 to 6 seconds, so the same numbers mean many more people signed in. `chatDeadline` never happened (the slowest step's p95 was 53 seconds): only a new question's first call gives up after `MODEL_QUEUE_SECONDS`, while an answer under way keeps waiting for each later slot, so the 240-second budget is reached only on a much busier copy or by a Portfolio answer with many model calls. The stub never had more than the configured number of calls in flight.
- **Memory and CPU.** At 40 people asking, the app used about 105 to 130 MiB and 5 to 20% of one CPU; the peaks (about 380 MiB and a full CPU) come from PIN checks, not answers. Sign-up, sign-in and unlock each run scrypt (`2^17`, 128 MiB and about a second of CPU each), at most `SCRYPT_CONCURRENCY` (2) at once, so memory stays well inside 1 GB; a burst of sign-ins waits its turn (with 30 people starting within a few seconds on one CPU, sign-in took a median of 23 s).
- **On the E2.1.Micro's CPU.** The rows above had one full CPU; the E2.1.Micro's baseline is 1/8 OCPU (about a quarter of one), with short bursts above it. With 20 people joining at once and the container limited to 0.25 CPU (`docker update --cpus=0.25`) after the first 100 seconds, only 4 of the 20 had finished signing up, signing in and unlocking after 5.5 minutes: sign-up took a median of 43 s, sign-in 42 s (up to 3.7 minutes) and unlock about 200 s, the CPU stayed at its limit, and the 17 answers those 4 people got took twice as long as on one CPU (p50 9.8 s for 4.5 s of model time), though none failed. The test is pessimistic (each person signs up, signs in and unlocks, three rounds of scrypt, where a real person signs up once), but on this server the CPU, not memory or the model slots, limits a burst of sign-ins: when inviting a team, let people join over several minutes rather than all at once, and expect the first unlocks after a deploy (a restart locks every profile) to be slow. Sign-in and unlock are not streamed, so behind a Cloudflare Tunnel a call slower than its 100-second limit is cut off and has to be repeated; Caddy has no such limit. More `SCRYPT_CONCURRENCY` should not help when the CPU is already full (not measured). An Always Free Ampere A1 instance (up to 4 OCPUs) would remove this limit if one can be had.
- **Recommended for the hosted copy.** Keep `MODEL_QUEUE_SECONDS=20` and `CHAT_DEADLINE_SECONDS=240` and `SCRYPT_CONCURRENCY=2`. Raise `MODEL_CONCURRENCY_OPENROUTER` to 8 once more than about ten people use the copy at the same time: 8 slots doubled the answers a minute with no busy answers at 30 people and no change in memory, so the server is not the limit; the provider's rate limit and spending are, so keep the number under what the OpenRouter account allows. Keep `MODEL_CONCURRENCY_OPENAI` at 4, since it only takes the fallback's share. If `modelBusy` shows up in the logs at the default, raise the concurrency rather than `MODEL_QUEUE_SECONDS`: a longer queue only makes people wait longer for the same answers a minute.

## Upgrading an existing server

Changes to the files in `deploy/` (Compose files, `update.sh`, systemd units) are **not** shipped by the automatic image updates: only the `app` image is. Repeat the relevant steps by hand when a release changes them. For the release that added the non-root image, the separate tunnel file, `ca-mode:current` and the failure alert:

1. **Before merging it** (the old image runs as root and ignores ownership, so this is safe early): `sudo chown -R 10001:10001 /srv/ca-mode/data /srv/ca-mode/key /srv/ca-mode/backups`. Without it the new image cannot open the database, fails its health check, and `update.sh` rolls back and marks it bad; then do this step and `sudo rm /srv/ca-mode/update/bad`.
2. After it is on `main`, in the deploy folder: `git pull`, then check `COMPOSE_FILE` in `.env` still names your way in (`docker-compose.caddy.yml`, or the new `docker-compose.tunnel.yml` instead of relying on `docker-compose.yml`), and add `CA_MODE_IMAGE=` and optionally `CA_MODE_ALERT_URL=` from `.env.example`.
3. Reinstall the script and units: `sudo install -m 755 update.sh /usr/local/bin/ca-mode-update`, `sudo install -m 644 ca-mode-update.service ca-mode-update-failed.service ca-mode-update.timer /etc/systemd/system/`, `sudo systemctl daemon-reload`.
4. `sudo /usr/local/bin/ca-mode-update` once (tags `ca-mode:current`), then `docker compose up -d` to apply the new log rotation and grace period to every container. `docker compose config --services` should list `app` and your way in only.

For the release that added the model queue, the chat time budget and `/readyz`, nothing on the server has to change: the defaults apply with the image. Optionally add `MODEL_CONCURRENCY` (the Mac's `OLLAMA_NUM_PARALLEL`), `MODEL_QUEUE_SECONDS` and `CHAT_DEADLINE_SECONDS` to `app.env` (then `docker compose up -d`), and point an uptime monitor at `/readyz`.

For the release that streams chat progress, the image carries the change, but `deploy/app.env` may hold a workaround it no longer needs: remove `CHAT_DEADLINE_SECONDS=90` (and any lowered `AGENT_DEADLINE_SECONDS` / `PLAN_DEADLINE_SECONDS`) from it, then `docker compose up -d`. Without that step answers still work but are cut off at the lowered limit. `deploy/Caddyfile` needs no change: Caddy passes the event stream through live.

For the release that moved answers to an API provider (OpenRouter, with OpenAI as the backup), after it is on `main` and the new image is live (the old image does not know `openrouter`; until these steps are done, answers still come from the Mac):

1. Edit `deploy/app.env` (see `app.env.example`). Remove `OLLAMA_MODEL=ca-mode`, `AI_PROVIDER=ollama`, `MODEL_CONCURRENCY=1` and the comment saying to leave the cloud keys empty: a leftover `OLLAMA_MODEL` keeps Ollama, now unreachable, as the provider people get. Add `AI_PROVIDER=openrouter`, `AI_FALLBACK_PROVIDER=openai`, `OPENROUTER_API_KEY=<key>`, `OPENROUTER_MODEL=openai/gpt-oss-120b`, `OPENAI_API_KEY=<key>`, `OPENAI_MODEL=gpt-5.4-mini`, and optionally `MODEL_CONCURRENCY_OPENROUTER=4` / `MODEL_CONCURRENCY_OPENAI=4`. Without an OpenRouter key yet, leave `OPENROUTER_API_KEY` empty: the app then answers with OpenAI (a provider named in `AI_PROVIDER` but not set up is skipped) and needs no change when the key is added. Leave `GROQ_API_KEY` empty unless it is on a paid tier: the free tier's 8K tokens a minute cannot fit the general agent's prompt.
2. In the deploy folder, `git pull` (the new `docker-compose.yml` no longer requires `MAC_TAILSCALE_IP`), then `docker compose up -d`.
3. Check `docker compose logs app | grep -E "provider_failover|model_call_retry|provider_error"` after the first few answers, and that `/readyz` says `"model": "ok"` (it no longer checks the Mac). Open an answer's trace on the Activity page: it names the provider. If every answer says OpenRouter failed and OpenAI wrote it, OpenRouter found no host for the model that supports tool calls and keeps no prompts (often HTTP 404): set `OPENROUTER_PROVIDER_ORDER` to a host that does, or pick another `OPENROUTER_MODEL`.
4. Every profile is asked to accept the updated privacy notice once (it now says a hosted copy sends questions to OpenRouter, and to OpenAI when OpenRouter fails); scheduled snapshots pause until each profile accepts.
5. The Mac and Tailscale are no longer in the request path: Ollama on the Mac can be stopped, and `tailscale serve` turned off, unless `deploy/pull-backups.sh` still uses Tailscale to reach the server.

For the release that added holding logos, optionally put `LOGO_DEV_TOKEN=<your logo.dev publishable key>` on the server (without it stocks show letters; fund logos need no key), then `docker compose up -d`. The app reads it from `deploy/app.env`, the file Compose passes to the app container (`deploy/.env` only feeds Compose itself, so a key placed there never reaches the app unless `docker-compose.yml` lists it). Every profile is asked to accept the updated privacy notice once.
