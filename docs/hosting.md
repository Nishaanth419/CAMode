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

## Continuous replication (Litestream)

Daily backups lose up to a day of chats and snapshots, and they live on the server's own disk. [Litestream](https://litestream.io) closes both gaps: a sidecar container (`deploy/docker-compose.litestream.yml`, Litestream 0.5.18 pinned by digest) follows the database's write-ahead log and copies every change to a Cloudflare R2 bucket within about 10 seconds, plus a full snapshot each day, kept 7 days (`deploy/litestream.yml`).

```mermaid
flowchart LR
    App["app container<br/>/app/.data/codemode.sqlite3 (WAL)"] --- Disk[("/srv/ca-mode/data")]
    Disk --- LS["litestream container<br/>/data only, no key"]
    LS -->|"changes every 10 s<br/>snapshot daily, kept 7 days"| R2[("R2 bucket<br/>LITESTREAM_PATH/")]
    Backups[("/srv/ca-mode/backups<br/>daily files")] --> Off["ca-mode-offsite.timer<br/>verify, then rclone copy"]
    Off --> R2D[("R2 bucket<br/>daily/")]
    Key[("/srv/ca-mode/key<br/>master.key")] -.->|"never"| R2
```

- **Nothing in the app changes.** The database already runs in WAL mode (`db.initialize_db`) with a 30-second busy timeout, which is what Litestream needs. The daily and manual backups use SQLite's online backup API, which reads through the same WAL, so they work while Litestream runs (checked in the drill below).
- **What goes to R2.** The whole database file and its changes: sealed chat history, snapshots and goals (unreadable without each profile's PIN or recovery code), plus what is stored plainly (profile display names, Google email addresses, plans, question counts, consent, sign-in times) and the INDmoney and broker tokens, which are encrypted with the master key. The master key folder is never mounted into the sidecar, so it is never sent: keep your own copy of `/srv/ca-mode/key/master.key` apart from the bucket, as the backups section above says. Without it, a restored database cannot read its tokens (people reconnect INDmoney); without a profile's PIN or recovery code, its history stays sealed.
- **The privacy notice first.** This sends everyone's stored data to Cloudflare, so turn it on only once the privacy notice says so (and that deleted data stays in the replica for up to 7 days and in the daily copies for `OFFSITE_KEEP_DAYS`); the notice change bumps `POLICY_VERSION`, which asks every profile again.
- **Cost.** R2's free allowance (at the time of writing 10 GB stored and a million writes a month, no charge for downloads) covers this app's database many times over. Check [R2 pricing](https://developers.cloudflare.com/r2/pricing/) and set a Cloudflare billing notification if your account has a card on file.

**Set it up** (owner steps, once):

1. In Cloudflare: R2 → *Create bucket* (for example `ca-mode-backups`, location hint Asia-Pacific). Then R2 → *Manage API tokens* → *Create API token*, permission *Object Read & Write*, limited to that one bucket. Note the access key ID, secret and the S3 endpoint `https://<account id>.r2.cloudflarestorage.com`.
2. In `deploy/.env`, fill `LITESTREAM_ACCESS_KEY_ID`, `LITESTREAM_SECRET_ACCESS_KEY`, `LITESTREAM_BUCKET`, `LITESTREAM_ENDPOINT` (and `LITESTREAM_PATH`, default `codemode`), and add `:docker-compose.litestream.yml` to the end of `COMPOSE_FILE`. `deploy/.env` stays on the server and is never committed; `chmod 600 deploy/.env`.
3. `docker compose up -d`, then `docker compose logs litestream`: it should report the database and its first snapshot. It runs as uid 10001 like the app, with a 256 MB memory limit (it uses a few tens of MB).
4. Run the restore drill below once, and again after any change to these files.

**Restore drill.** `sh restore-drill.sh` in the deploy folder (as the user that runs Docker) restores the newest replica into a new temporary folder, never over `/srv/ca-mode/data`; checks it with `scripts.backup verify` (SQLite's integrity check, CA Mode's tables and row counts) next to the live database's counts; starts a throwaway app container on the copy with **no network** (it cannot refresh a token or answer anyone), the master key read-only and no snapshots or backups; waits for `/healthz` and `/readyz`; and removes both. Exit status 0 means it passed. `CA_MODE_DRILL_IMAGE` picks another image (default `ca-mode:current`).

*Drill result, 2026-12-03, on a development machine* (Docker, the same Compose files with an S3-compatible stand-in for R2, a generated master key, never real data): three profiles created through the API, Litestream replicated and compacted, `scripts.backup now` ran alongside it; the drill restored the replica, `verify` reported `3 users, 0 chats, 0 portfolio_snapshots` matching the live database, and the throwaway container answered `/healthz` `{"ok":true}` and `/readyz` `{"ok":true,"checks":{"database":"ok","model":"ok"}}`, in about 4 seconds. The full disaster path below was also run: the database deleted, restored in place, a restored profile signed in with its PIN, a fourth profile added, replication carried on, and a second restore showed four profiles.

**Restoring for real** (the database is lost or damaged):

```bash
cd /srv/ca-mode/app
docker compose stop app litestream
# Keep what is there, in case: move the database, its -wal/-shm files and Litestream's state folder aside.
D=/srv/ca-mode/damaged-$(date +%F) && sudo mkdir "$D"
sudo sh -c "mv /srv/ca-mode/data/codemode.sqlite3* /srv/ca-mode/data/.codemode.sqlite3-litestream $D/"
docker compose run --rm --no-deps litestream restore -config /etc/litestream.yml /data/codemode.sqlite3
docker compose run --rm --no-deps app python -m scripts.backup verify /app/.data/codemode.sqlite3
docker compose up -d
```

Everyone signs in again (a restart locks every profile). To go back further than the replica's 7 days, restore a daily backup with `scripts.backup restore` instead (from `/srv/ca-mode/backups`, the Mac's copies, or the bucket's `daily/` folder below). After restoring an **older** file like that, set a new `LITESTREAM_PATH` (for example `codemode-2`) before starting Litestream again, so it starts a fresh replica instead of mixing with the newer one; delete the old folder in R2 once the new one has a snapshot.

## Off-site daily copies

The daily backup files can also go to the same bucket, so a lost server or a closed Oracle account does not take every restore point with it. `deploy/offsite-backups.sh` (installed as `/usr/local/bin/ca-mode-offsite`, run every 6 hours by `ca-mode-offsite.timer`) checks each daily file (`codemode-<time>.sqlite3`, never the `-manual` ones) with `scripts.backup verify`, copies those that pass to `<bucket>/daily/` with [rclone](https://rclone.org) (a pinned image, the `offsite` tool service in `docker-compose.litestream.yml`, set up from the `LITESTREAM_*` keys alone), and deletes copies older than `OFFSITE_KEEP_DAYS` (30). Files already in the bucket are skipped. A file that fails its check is not copied, and the run fails, which starts `ca-mode-alert@.service`. `sh offsite-backups.sh --dry-run` says what it would copy and delete without changing anything. As with Litestream, only database files are sent, never the master key.

To restore from one: download it from the R2 dashboard (or `docker compose run --rm --no-deps offsite copy r2:<bucket>/daily/<file> /tmp`), copy it to `/srv/ca-mode/backups/`, and follow "Restoring for real" with `scripts.backup restore <file>` in place of the Litestream line.

## Uptime checks and alerts

Two kinds of signal, both free:

**From outside: an uptime monitor.** Create a free account at [UptimeRobot](https://uptimerobot.com) or [Better Stack](https://betterstack.com/uptime) and add two HTTPS monitors:

| Monitor | URL | Alert | Why |
| --- | --- | --- | --- |
| Up | `https://<host>/healthz` | page: phone app push (and email) after 2 failed checks | the process is not answering: Docker, Caddy, the server or Oracle is down |
| Ready | `https://<host>/readyz` | warn: email only | the database query failed (or, with Ollama, the Mac is asleep); the app may still serve pages |

Use the default 5-minute interval. Neither endpoint appears in the access log or calls an AI provider. Never let a monitor restart anything: `update.sh` and Docker's healthcheck already act on `/healthz`.

**From inside: log alerts.** `deploy/log-alerts.py` (installed as `/usr/local/bin/ca-mode-log-alerts`, run every 15 minutes by `ca-mode-log-alerts.timer`) reads the last 15 minutes of the app's log and POSTs one line to `CA_MODE_ALERT_URL` when an event reaches its count: `agent_run_failed` 5, `provider_error` 5 (a chat that failed because the provider returned an error, logged as `chat_answer_failed code=provider_error`), `provider_failover` 5, `provider_timeout` 5, `snapshot_refresh_failed` 3. The same event alerts again only after 120 minutes. The alert carries counts and the host name only, never log text. `CA_MODE_ALERT_THRESHOLDS`, `CA_MODE_ALERT_WINDOW` and `CA_MODE_ALERT_REPEAT_MINUTES` in `deploy/.env` change those numbers. To see what it would send without sending: `sudo python3 /usr/local/bin/ca-mode-log-alerts --dry-run`.

`CA_MODE_ALERT_URL` is the same setting the update alert uses: any URL that takes a plain-text POST. With [ntfy.sh](https://ntfy.sh), use a long random topic name (topics are public to anyone who guesses the name) and subscribe to it in the ntfy phone app. `ca-mode-alert@.service` sends the same kind of line when the off-site copy or the log check itself fails.

## Error reports (Sentry)

Optional. With `SENTRY_DSN` in `deploy/app.env`, unhandled errors and `ERROR` log lines that carry an exception are sent to [Sentry](https://sentry.io) (`app/error_reports.py`, sentry-sdk 2.75.0). Without it, the SDK is never started and nothing is sent.

What leaves the server is rebuilt from an allowlist: the exception's **type** (never its message, which can quote a question or a provider's reply), the stack frames' module, file, function and line (no local variables, no source lines), the route **template** (`/api/chats/{chat_id}/messages`, never the address, ids or query string), the HTTP method, the `Accept`, `Content-Type` and `Content-Length` headers, the release and the environment. Request bodies, cookies, other headers, breadcrumbs, user, tags and extra data are dropped, and `send_default_pii` is off, so no IP address is attached. 2% of requests (`SENTRY_TRACES_SAMPLE_RATE`, 0 turns it off) send a performance trace with the route, timings and span names only. `tests/test_error_reports.py` sends a request carrying a PAN-like string, tokens, a cookie, an email and a chat message through a real Sentry client and checks none of them is in what would be sent.

Set it up (owner steps):

1. Create a free Sentry account and a *Python / FastAPI* project. Choose the data region when creating the organization (EU or US); the privacy notice should name it. In the organization's *Security & Privacy* settings turn on *Prevent storing of IP addresses* and leave the default data scrubbers on, as a second guard.
2. Put the project's DSN in `deploy/app.env` as `SENTRY_DSN=` (optionally `SENTRY_ENVIRONMENT`), then `docker compose up -d`. `docker compose logs app | grep error_reports_enabled` shows it started.
3. Send a test event: `docker compose exec app python -c "import sentry_sdk; from app import error_reports; error_reports.init(); sentry_sdk.capture_exception(RuntimeError('test')); sentry_sdk.flush()"`. It appears in Sentry as a `RuntimeError` with no message.
4. The release is the image's commit (`APP_REVISION`, set when the "Publish image" workflow passes `--build-arg APP_REVISION=<sha>`), or `SENTRY_RELEASE` when set.

The privacy notice has to mention error reports before `SENTRY_DSN` is set on a copy other people use (a `POLICY_VERSION` bump asks every profile again).

## Admin metrics

The admin page's *Answers* section shows, for the last 14 days: answers per day, the failure rate and failures by error code, p50 and p95 answer time, how many answers came from the backup provider after a failover, and for each provider the answers, failures, tokens per answer and estimated cost per answer. It needs no PIN: chat runs are sealed, so each answer instead adds one anonymous row to `answer_metrics` (`app/answer_metrics.py`) holding the local day (no time), the agent, the outcome and error code, the provider and whether it failed over, the duration, the number of model calls and the prompt and completion token counts. No profile, chat, question, answer or figure is stored, rows are kept 90 days, and profiles in private mode are never counted. Recording is **off** until `ANSWER_METRICS_ENABLED=true` is in `deploy/app.env`: turn it on once the privacy notice describes these rows (the section says "Not recorded" until then).

The cost is estimated when the page is read, from prices in `deploy/app.env` in US dollars per million tokens: `PRICE_OPENROUTER_INPUT_PER_MTOK` / `PRICE_OPENROUTER_OUTPUT_PER_MTOK`, `PRICE_OPENAI_INPUT_PER_MTOK` / `PRICE_OPENAI_OUTPUT_PER_MTOK` (any provider name works). Copy them from the provider's model page. A provider without both prices, or whose answers reported no token counts, shows no cost rather than zero. The total includes failed attempts, which spend tokens too.

## Server hardening (Oracle Cloud)

For the Always Free E2.1.Micro in Hyderabad running Ubuntu 24.04. Do these from a second SSH session and keep the first open until the new way in is proven.

**Automatic security updates.** Ubuntu 24.04 installs `unattended-upgrades` and turns it on for security updates. Check, then let it reboot when a kernel update needs one:

```bash
cat /etc/apt/apt.conf.d/20auto-upgrades     # both lines should end in "1"; if not: sudo dpkg-reconfigure -plow unattended-upgrades
sudo tee /etc/apt/apt.conf.d/52ca-mode <<'EOF'
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "23:00";
EOF
sudo unattended-upgrade --dry-run --debug 2>&1 | tail -5
```

The time is the server's (UTC on Oracle's images, so 23:00 is 04:30 in India). Every container comes back by itself (`restart: unless-stopped`); everyone signed in enters their PIN again, as after any restart.

**SSH only over Tailscale.** Install Tailscale (`curl -fsSL https://tailscale.com/install.sh | sh`, then `sudo tailscale up`) and check `ssh ubuntu@<server's tailscale name>` works from your computer. Then remove the internet's way to port 22 at Oracle's edge: in the OCI console, *Networking → Virtual cloud networks → the server's VCN → its subnet → the security list*, delete the ingress rule for TCP 22 from `0.0.0.0/0`. Leave sshd and the host's rule for port 22 as they are: if Tailscale ever breaks, adding the TCP 22 rule back to the security list (for your own address only, `<ip>/32`) is the way back in, and it needs no access to the server.

**Only 80 and 443 open.** The security list's ingress rules should then be TCP 80 and TCP 443 from `0.0.0.0/0` (Caddy; with the Cloudflare tunnel instead, neither is needed) and Oracle's default ICMP rules (type 3 code 4 from anywhere and type 3 from the VCN, which path-MTU discovery needs). Delete anything else. Check from outside the tailnet: `nc -vz -w 5 <public ip> 22` should time out, `curl -I https://<host>/healthz` should answer.

On the host, Oracle's Ubuntu images ship their own `iptables` rules (`/etc/iptables/rules.v4`, loaded by `netfilter-persistent`): they reject everything but SSH and keep the rules for Oracle's internal addresses (`169.254.0.0/16`), which the instance needs to boot. Keep using them and **do not enable `ufw`**, which replaces those rules (Oracle warns this can leave an instance unreachable). If 80 and 443 are not already allowed there, insert them before the final `REJECT` line of the `INPUT` chain in `/etc/iptables/rules.v4`:

```
-A INPUT -p tcp -m state --state NEW -m tcp --dport 80 -j ACCEPT
-A INPUT -p tcp -m state --state NEW -m tcp --dport 443 -j ACCEPT
```

then `sudo netfilter-persistent reload` and `sudo iptables -S INPUT` to check. Docker's published ports skip the `INPUT` chain, so the security list is what really guards them; that is why only Caddy publishes any (`docker compose ps` lists `0.0.0.0:80` and `:443` on `caddy` only) and the app, Litestream and the tunnel publish none. `sudo ss -tlnp` should show nothing else listening on a public address but `sshd`.

## Pay As You Go with a ₹1 budget alert

An Always Free account stays free after upgrading to Pay As You Go, and gains two things: its Always Free compute instances are no longer reclaimed when idle, and Ampere A1 capacity is easier to get. The risk is creating something that is not free by mistake, so add an alert that fires on the first rupee (owner steps, in the OCI console):

1. *Billing & Cost Management → Upgrade and Manage Payment → Upgrade to Pay As You Go*, and add a card. Always Free resources remain free.
2. *Billing & Cost Management → Budgets → Create Budget*: target the root compartment, monthly, amount **1** (the tenancy's currency, INR). Add an alert rule *Actual spend* greater than 100% of the budget, and a second one *Forecast spend* greater than 100%, both emailing you.
3. From then on, create only resources labelled **Always Free-eligible** in the console (compute shapes `VM.Standard.E2.1.Micro` and `VM.Standard.A1.Flex` within 4 OCPUs and 24 GB in all, boot and block volumes within 200 GB in all). Never pick another shape. Budgets are checked periodically, so an alert can arrive hours after a charge starts: delete anything unexpected at once.

## Moving to an Always Free A1 instance

The Arm (Ampere A1) shape is also Always Free, with far more room than the 1 GB E2.1.Micro: up to 4 OCPUs and 24 GB of memory across all A1 instances. The published image is built for Arm too. Oracle often has no free A1 capacity in a region, so `deploy/oci-a1-retry.sh` keeps asking until it gets one. Run it on your own computer with the [`oci` CLI](https://docs.oracle.com/en-us/iaas/Content/API/SDKDocs/cliinstall.htm) set up (`oci setup config`), ideally after the Pay As You Go upgrade above.

The script only ever asks for `VM.Standard.A1.Flex`. It refuses more than 4 OCPUs or 24 GB, counts the A1 instances and boot volumes the compartment already has, and refuses anything that would go past 4 OCPUs, 24 GB or 200 GB of boot volumes together (the E2.1.Micro's boot volume counts). It retries only on "Out of host capacity" (or too many requests), every `A1_RETRY_SECONDS` (60), up to `--max-attempts` (1440, about a day); any other error stops it. Defaults: 2 OCPUs, 12 GB, a 50 GB boot volume.

```bash
export OCI_COMPARTMENT_ID=<tenancy OCID>        # Profile menu → Tenancy → OCID
export OCI_AVAILABILITY_DOMAIN=$(oci iam availability-domain list --query 'data[0].name' --raw-output)
export OCI_SUBNET_ID=<the server's public subnet OCID>
export OCI_IMAGE_ID=$(oci compute image list --compartment-id "$OCI_COMPARTMENT_ID" \
  --operating-system "Canonical Ubuntu" --operating-system-version "24.04" --shape VM.Standard.A1.Flex \
  --sort-by TIMECREATED --query 'data[0].id' --raw-output)
sh deploy/oci-a1-retry.sh --dry-run    # shows current usage and the request; creates nothing
sh deploy/oci-a1-retry.sh              # leave it running (in tmux, say) until it prints the new instance's OCID
```

**Migrating to it**, once it exists (keep the old server running until the last step):

1. On the new instance, follow [2. On the server](#2-on-the-server) and [Server hardening](#server-hardening-oracle-cloud): Docker, Tailscale, the folders owned by 10001, the security list (the new instance shares the subnet and its list), unattended upgrades. Copy `deploy/.env` and `deploy/app.env` from the old server over Tailscale, and the master key from your own copy to `/srv/ca-mode/key/master.key` (owned by 10001, mode 600). Set a new `LITESTREAM_PATH` (for example `codemode-a1`) so the new server starts its own replica.
2. On the old server, stop changes: `sudo systemctl stop ca-mode-update.timer`, then `docker compose stop app`, then take a last backup with `docker compose run --rm --no-deps app python -m scripts.backup now`. Copy that file (the newest `-manual` one in `/srv/ca-mode/backups`) to the new server's `/srv/ca-mode/data/codemode.sqlite3` (via your computer over Tailscale), owned by 10001.
3. The sslip.io host name contains the IP, so a new IP means a new name: set `SITE_ADDRESS` in `deploy/.env` and `APP_ORIGIN` in `deploy/app.env` to the new one, add `https://<new host>/auth/google/callback` to the Google OAuth client's redirect URIs (and the new origin to its JavaScript origins), and point the uptime monitors at the new host. (If the old instance uses a reserved public IP, moving that IP to the new instance keeps the old name and skips this step.)
4. On the new server: `sudo /usr/local/bin/ca-mode-update` (install it first, as in [Automatic updates](#automatic-updates)), then `docker compose up -d`, then `sh restore-drill.sh` once Litestream has its first snapshot. Sign in to check; everyone signs in again on the new host name. INDmoney tokens move with the database; anyone whose renewal fails reconnects.
5. Install the timers ([Upgrading an existing server](#upgrading-an-existing-server) lists them). Keep the old instance **stopped**, not deleted, for a week as the way back, then terminate it with its boot volume (a stopped instance's boot volume still counts toward the 200 GB).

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

For the release that added Litestream, off-site copies, log alerts, error reports and answer metrics, the image needs nothing on the server and changes nothing by itself: answer metrics, Litestream, off-site copies and error reports all stay off until turned on. Litestream, off-site copies, error reports and answer metrics each need the privacy notice to describe them first (a later release); the log check and the hardening steps do not. Each step is optional and can be done in any order, after `git pull` in the deploy folder:

1. **Alerts and the log check** (needs only `CA_MODE_ALERT_URL` in `deploy/.env`):
   ```bash
   sudo install -m 755 log-alerts.py /usr/local/bin/ca-mode-log-alerts
   sudo install -m 644 ca-mode-alert@.service ca-mode-log-alerts.service ca-mode-log-alerts.timer /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now ca-mode-log-alerts.timer
   sudo python3 /usr/local/bin/ca-mode-log-alerts --dry-run   # counts, and what it would send
   ```
2. **Litestream**: create the R2 bucket and token, add the `LITESTREAM_*` values and `:docker-compose.litestream.yml` (end of `COMPOSE_FILE`) to `deploy/.env` as in [Continuous replication](#continuous-replication-litestream), `docker compose up -d`, check `docker compose logs litestream`, then `sh restore-drill.sh`.
3. **Off-site daily copies** (after step 2, which provides the bucket and keys; optionally `OFFSITE_KEEP_DAYS` in `deploy/.env`):
   ```bash
   sudo install -m 755 offsite-backups.sh /usr/local/bin/ca-mode-offsite
   sudo install -m 644 ca-mode-alert@.service ca-mode-offsite.service ca-mode-offsite.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo /usr/local/bin/ca-mode-offsite --dry-run && sudo systemctl enable --now ca-mode-offsite.timer
   ```
4. **Error reports, answer metrics and cost estimates**: add `SENTRY_DSN` and `ANSWER_METRICS_ENABLED=true` (each once the privacy notice describes it) and the `PRICE_*` values to `deploy/app.env` (see `app.env.example`), then `docker compose up -d`.
5. **Uptime monitors**, [Server hardening](#server-hardening-oracle-cloud) and [Pay As You Go](#pay-as-you-go-with-a-1-budget-alert) are done outside the deploy folder; follow those sections.
