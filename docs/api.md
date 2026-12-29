# API

[← Back to the README](../README.md)

```mermaid
flowchart TD
    Req["Request"] --> Public{"Public route?<br/>/healthz, /api/providers, /api/session,<br/>sign-up/in/claim/out, /auth/google/*,<br/>/, /privacy, /pricing, robots, sitemap"}
    Public -->|"yes"| Handle["Handled"]
    Public -->|"admin route"| Admin{"Admin session?"}
    Admin -->|"no"| A401["401 adminRequired<br/>(404 when admin is off)"]
    Admin -->|"yes"| Handle
    Public -->|"no"| Prof{"Signed-in profile?"}
    Prof -->|"no"| P401["401 profileRequired"]
    Prof -->|"yes"| Unl{"Reads sealed history?"}
    Unl -->|"yes, not unlocked"| U403["403 unlockRequired"]
    Unl -->|"no / unlocked"| Cons{"Creates or sends<br/>(chat, goals, tools, snapshot, connect)?"}
    Cons -->|"yes, notice not accepted"| C403["403 consentRequired"]
    Cons -->|"ok"| Handle
```

| Method and path | Purpose |
| --- | --- |
| `GET /api/session` | Current profile, INDmoney status, `usage` (plan, today's questions, `brokerLimit` and `brokersConnected`), `authMode` (`local` or `google`), `account` (Google mode: the signed-in email, or `{email, name, pending, canClaim}` for a Google account without a profile), the list of profiles (local mode only; always empty with Google sign-in), `backupsInApp` (`false` with `ADMIN_EMAILS` set, so the profile dialog hides backups), and `turnstileSiteKey` when sign-up uses Turnstile |
| `POST /api/users` | Create a profile and sign in (body: `{"displayName", "pin", "turnstileToken"?}`); with Google sign-in, only for a Google account just signed in (else `401 {"signInRequired": true}`), and linked to it |
| `POST /api/session/login`, `POST /api/session/logout` | Sign in to a profile with its PIN (local mode only; `404` with Google sign-in); sign out |
| `GET /auth/google/start`, `GET /auth/google/callback` | Google sign-in (`AUTH_MODE=google`); the callback redirects to `/`, or to `/?signInError=cancelled\|expired\|failed` |
| `POST /api/account/claim` | Google sign-in: link the Google account just signed in to an unclaimed profile (body: `{"displayName", "pin"}`); `401` with one message for any unknown name, claimed profile or wrong PIN, `429` when locked, `403` when `ALLOW_PROFILE_CLAIMS=false` |
| `POST /api/session/unlock` | Unlock the signed-in profile's history after a restart (body: `{"pin": ...}`) |
| `POST /api/session/recover` | Set a new PIN with the recovery code and sign in (body: `{"userId", "recoveryCode", "newPin"}`; with Google sign-in `userId` may be left out and only the signed-in profile can be reset); returns a new recovery code. Every other session of the profile is signed out |
| `POST /api/users/me/recovery-code` | Replace the recovery code (body: `{"pin": ...}`) |
| `GET /api/profile`, `PUT /api/profile` | Read or update the profile details (with `updatedAt`) |
| `GET /api/goals`, `POST /api/goals` | List goals, each with its `plan`, `suitability`, `followUps` and `mapping`, plus `fundData` and `portfolio` totals; create one (`201` with `Location`; `409` at 10 goals) |
| `GET /api/goals/{id}`, `PUT /api/goals/{id}`, `DELETE /api/goals/{id}` | Read, replace, or delete a goal |
| `GET /api/goals/{id}/funds?category=` | INDmoney fund figures for one of the goal's suitable categories (`422` for an unknown or unsuitable category) |
| `POST /api/goals/plan` | Calculate a plan without saving (body: `currency`, `targetAmount`, one of `targetDate` or `horizonYears`, `savedAmount`, `monthlyContribution`, optional `assumedReturnPct`, `inflationPct`, `flexibility`, `liquidityNeed`, `riskTolerance`, `lossCapacity` and `annualReturnPcts` with 1 to 4 returns between -20 and 30); the response adds `suitability` and `followUps` |
| `GET /api/goals/allocations`, `PUT /api/goals/allocations` | Every holding in the latest snapshot with its split across goals; replace one holding's split (`{"holdingKey", "goals": [{"goalId", "pct"}], "generalWealthPct"}`; `422` over 100% or for an unknown goal or holding, `409` without a snapshot) |
| `GET /api/decisions`, `POST /api/decisions`, `PUT /api/decisions/{id}`, `DELETE /api/decisions/{id}` | Recorded decisions (body: `{"text", "decidedOn"?, "goalId"?}`) |
| `GET /api/context`, `DELETE /api/context` | Everything the assistant may use, grouped as `confirmed`, `observed` and `inferred` (always empty); remove all goals, decisions and profile details |
| `DELETE /api/users/me` | Delete the signed-in profile (body: `{"pin": ...}`) |
| `GET /api/privacy` | Privacy notice, its version, whether it needs accepting, and the profile's storage settings |
| `POST /api/privacy/consent` | Accept the notice and set storage settings (body: `{"policyVersion", "storageMode": "device" \| "private", "snapshotRetentionDays": 30 \| 90 \| 180 \| 365}`); needs the unlocked session |
| `POST /api/users/me/export` | Download the profile's data as JSON (body: `{"pin": ...}`) |
| `DELETE /api/users/me/history` | Delete the profile's chats, answer runs, snapshots, investigations, and CAS holdings; needs the unlocked session |
| `POST /api/investigations` | Investigate the change between the latest snapshot and an earlier one (body: `{"baselineDate": "YYYY-MM-DD"}`, optional); `201` with `Location` when the run was saved, `200` when it was not (private mode) |
| `GET /api/runs?limit=50`, `GET /api/runs/{id}`, `DELETE /api/runs/{id}` | List, read, or delete saved answer runs: the steps behind each chat answer (model and tool calls with token counts, retries, checks, the task contract's verdict and how the answer ended). `POST /api/chat` returns the run's id in `X-Agent-Run` |
| `GET /api/investigations?limit=20`, `GET /api/investigations/{id}`, `DELETE /api/investigations/{id}` | List, read, or delete saved investigations; list items carry `updatedAt`, `durationMs`, `trigger`, `baselineDate`, `chatId`, `period`, `error`, `findingCount` and `warningCount` |
| `GET /api/cas`, `POST /api/cas`, `DELETE /api/cas/{id}` | List, upload (body: `{"password", "pdfBase64"}`), or delete CAS statements |
| `GET /api/chats`, `POST /api/chats` | List or create chats |
| `GET /api/chats/{id}`, `DELETE /api/chats/{id}` | Read or delete a chat |
| `POST /api/chat` | Send a message (see [Streaming answers](#streaming-answers) for the `Accept: text/event-stream` mode); returns the answer as text and the trace in `X-Agent-Trace` (and `X-Credits-Charged` / `X-Credits-Remaining` on the Individual plan); `429` over a [usage limit](accounts-and-access.md#limits-for-a-shared-copy) or `429 {"chatInFlight": true}` while the profile's previous answer is still running, `402 {"creditsExhausted": true}` with no [credits](accounts-and-access.md#plans-and-pricing) left, `503 {"modelBusy": true, "retryAfterSeconds"}` with `Retry-After` when every model slot stayed taken for `MODEL_QUEUE_SECONDS`, `504 {"chatDeadline": true}` past `CHAT_DEADLINE_SECONDS`. See [the request flow](how-it-works.md#a-chat-request-end-to-end) |
| `GET /api/portfolio` | The latest snapshot's computed `figures` and every holding, or `{available: false}` |
| `GET /api/snapshots?days=30` | Latest snapshot summary and net-worth history; with broker history also `includesBrokers` and, per point, `combinedInr` and `combined` |
| `POST /api/snapshots/refresh` | Capture a snapshot now |
| `GET /api/backups`, `POST /api/backups` | Backup status (directory, count, latest, schedule) or back up the whole database now; any signed-in profile on a copy without an admin page, `404` with `ADMIN_EMAILS` set (use `/api/admin/backups`) |
| `GET /api/market/indices` | Prices for the index strip: `{available, marketOpen, refreshSeconds, source, indices}`, each index with `id`, `label`, `price`, `change`, `changePct`, `asOf` (ms) and `expiresToday`; a figure Yahoo did not give is `null`. `refreshSeconds` says when to ask again (`null`: turned off). Any signed-in profile; does not extend the session |
| `GET /api/market/indices/all` | Every index behind the strip's See more: `{available, refreshSeconds, source, groups}`, each group with a `title` and `indices` in the same layout as above. Same terms |
| `GET /api/providers` | Configured AI providers |
| `GET /api/tools` | INDmoney tools available to the signed-in profile |
| `GET /api/brokers` | `{brokers, limit, connected}`: INDmoney first, then Zerodha, FYERS, Kotak Neo, Upstox, Dhan and Groww, each with `broker`, `name`, `auth` (`indmoney_oauth`, `mcp_login_tool`, `mcp_login_qr`, `oauth`), `status` (`disconnected`, `pending`, `connected`, `needs_login`), `logo` (`/brokers/<id>.png`), `holdingsAt`, `checkedAt`, `needsAttention`; `limit` is the plan's broker limit (`null` when none) and `connected` the count now |
| `GET /api/brokers/{id}/tools` | The tools the broker's server exposes with `access` (`read`, `not_enabled`, `write`); `{needsConnection: true, tools: []}` when an OAuth broker or INDmoney is not connected. `{id}` may be `indmoney` |
| `POST /api/brokers/{id}/connect` | Start a login: returns `loginUrl` (Kotak, which takes `{"ucc"}`) or `authorizeUrl` (Zerodha, FYERS, Upstox, Dhan, Groww). `403 {error, brokerLimitReached, limit, connected, pricingUrl}` on the Free plan at 2 brokers |
| `POST /api/brokers/{id}/verify`, `GET /api/brokers/{id}/status`, `POST /api/brokers/{id}/disconnect` | Kotak QR confirmation; the live login status (polled every 3 s while pending); remove the connection and its saved holdings and history |
| `GET /api/brokers/{id}/holdings?refresh=`, `GET /api/holdings/combined?refresh=` | One broker's holdings (live with `refresh`, else the saved copy, marked `stale`), and every source with one deduplicated total (`sources`, `combined`); `figures.by_held_type` gives value and P&L per asset type. In the combined view each mutual fund row has `fund_return` (`{xirr, absoluteReturnPct, returnReason, status, reason}`) when there is a detailed CAS, and `fundReturns` is `{available: true, statementTo}` or `{available: false, hint}` |
| `GET /auth/brokers/{id}/connect`, `GET /auth/brokers/{id}/callback` | OAuth sign-in for Upstox, Dhan and Groww; failures and the plan limit redirect to `/?brokerError=<id>` or `/?brokerError=limit` |
| `GET /auth/indmoney/connect`, `GET /auth/indmoney/callback`, `POST /auth/indmoney/disconnect` | INDmoney OAuth |
| `GET /healthz` | Liveness: the process answers (Docker's healthcheck and deploy rollbacks use it) |
| `GET /readyz` | Readiness for monitoring: `200 {ok, checks: {database, model}}`, or `503` when the database query or Ollama's `/api/tags` (3 s) fails |
| `POST /api/page-views` | Count one anonymous page view (body: `{"route"}`, an app page name); returns `{"counted"}`, `false` in private mode, without current consent, or when disabled |
| `GET /admin`, `GET /auth/admin/start` | The [admin page](accounts-and-access.md#admin-page) and its Google sign-in (the shared callback redirects to `/admin`, or `/admin?error=not_admin\|cancelled\|expired\|failed`); `404` without `ADMIN_EMAILS` |
| `GET /api/admin/session`, `POST /api/admin/sign-out` | The signed-in admin (`{"admin": {"email", "signedInAt"} \| null}`); end the admin session |
| `GET /api/admin/overview` | Totals, plans, the daily cap, backup status, page views and every profile (no sealed history) |
| `PUT /api/admin/profiles/{id}/plan`, `POST /api/admin/profiles/{id}/clear-lockout`, `POST /api/admin/profiles/{id}/sign-out`, `DELETE /api/admin/profiles/{id}` | Change a plan (`{"plan"}`), clear a PIN lock, end every session of a profile, delete a profile (`{"confirmName"}`, its name; `422` when it does not match) |
| `POST /api/admin/backups` | Back up the database now |
| `GET /privacy` | Privacy policy page, rendered from the same notice profiles accept (no profile needed) |
| `GET /pricing` | Pricing page, rendered from `plans.PLANS` (no profile needed) |
| `GET /robots.txt`, `GET /sitemap.xml` | Crawler rules (`/api/`, `/auth/` and `/admin` disallowed) and a sitemap listing only `/privacy` and `/pricing`; URLs use `APP_ORIGIN` |

### Streaming answers

Send `Accept: text/event-stream` with `POST /api/chat` to get progress while the answer is made; without it the route behaves as above. Refusals found before the answer starts keep their status codes and JSON bodies (`400`, `401`, `402`, `403`, `404`, `409`, `429`, `503 indmoneyUnavailable`), so a client handles them as before. `modelBusy` and `chatDeadline` arrive as `error` events, since the model is only asked after the stream starts. Once the answer starts the response is `200 text/event-stream` (`Cache-Control: no-cache`, `X-Accel-Buffering: no`) with these events, each `event: <name>` and one line of JSON `data:`:

- `progress`: `{seq, kind, name?, source?, status?}`. `seq` counts from 0. `kind` is `start`, `waiting` (queued for a model slot), `route`, `context`, `model_call`, `retry`, `validation`, `plan`, `tool_call` or `tool_result`. `name` is a fixed identifier (the route category, retry reason, check, plan stage, or a tool the request is allowed to use), `source` is `indmoney`, `broker`, `broker:<id>`, `analysis` or `saved`, and `status` (`ok` or `failed`) is on `tool_result`. It never holds arguments, results, questions or answer text.
- `delta`: `{text}`: a piece of the answer as the model writes it (Ollama, OpenAI and Groq; the planner, the router and model calls inside tools are not streamed, their text arrives in `answer`). It is a draft: append it to what is shown.
- `reset`: `{}`: throw the draft away. It follows a retry, a send-back by a check, or tool calls after preface text, and is sent only after some `delta`.
- `answer`: `{text, trace, runId?, questionsRemaining?, creditsRemaining?, creditsCharged?}`: the finished, checked answer, which always replaces the draft (charts are drawn only from it), and the same values the plain response sends in `X-Agent-Trace`, `X-Agent-Run`, `X-Questions-Remaining`, `X-Credits-Remaining` and `X-Credits-Charged`.
- `error`: `{status, trace, ...}`: the failure's status and its JSON body (for example `chatDeadline`, `modelBusy`, `creditsExhausted`) when it happens after the stream began.

A comment line `: keepalive` is sent every 15 seconds while nothing else is. Exactly one `answer` or `error` ends the stream. If the browser disconnects the answer still finishes and is saved with the chat; the client then reads it from `GET /api/chats/{id}`.

Everything except `/healthz`, `/readyz`, `/api/providers`, `/api/session`, the sign-up, sign-in, claim, and sign-out routes, the Google sign-in routes, the admin routes (which need an admin session instead: `401 {"adminRequired": true}`), and the public pages (`/`, `/privacy`, `/pricing`, `/robots.txt`, `/sitemap.xml`, static files) requires a signed-in profile. An unknown page returns an HTML 404 page; unknown `/api/` and `/auth/` paths keep the JSON `404 {"detail": "Not Found"}`. Creating chats, sending messages, saving goals and decisions, refreshing snapshots, listing tools, and connecting INDmoney or a broker also require the current privacy notice to be accepted; otherwise the API returns `403 {"consentRequired": true}`. Routes that read chats, snapshots, goals, decisions, or profile details, clear history, or change the privacy settings return `403 {"unlockRequired": true}` until this browser session has entered the PIN. When INDmoney does not answer a token refresh (network error, 5xx, 429), chat, snapshot refresh and tool routes return `503 {"indmoneyUnavailable": true}` with `Retry-After` instead of asking to reconnect, and `GET /api/session` keeps `connected: true`. `GET /api/session` without a stored session sets no cookie and stores nothing; the cookie is set on sign-in or Google sign-in start. Profile creation, sign-in, and unlocking return `recoveryCode` when a new code was just created.
