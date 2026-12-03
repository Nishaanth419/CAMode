# Privacy and data

[← Back to the README](../README.md)

- [DPDP Act 2023: the launch notice](#dpdp-act-2023-the-launch-notice)
- [Local data and privacy](#local-data-and-privacy)
- [Consent and storage modes](#consent-and-storage-modes)
- [Database reference](#database-reference)
- [Backups](#backups)

## DPDP Act 2023: the launch notice

> **Draft for legal review, not legal advice.** Every value still to be filled in is marked `[[OWNER: …]]`; list them with `grep -rnF '[[OWNER:' app docs`. The open questions (SEBI, INDmoney terms, provider DPAs, Google verification, DPDP Rules dates) are in [launch-compliance.md](launch-compliance.md).

Notice version `2026-12-03.1` (`app/privacy.py`) adds what India's Digital Personal Data Protection Act, 2023 asks a notice to say. Its sections, in order, are on `/privacy`; the values the owner fills in are constants at the top of `app/privacy.py` (`DATA_FIDUCIARY`, `HOSTED_SITE`, `GRIEVANCE_OFFICER`, `GRIEVANCE_RESPONSE`, `BREACH_TIMELINE`) and `GOVERNING_LAW` in `app/public_pages.py`.

- **Data fiduciary**: `[[OWNER: legal entity name]]`, `[[OWNER: registered address]]`, for the hosted copy at `[[OWNER: hosted site address]]`. A copy someone runs for themselves is theirs.
- **Purposes**: sign-in and profile security; answers; reading, valuing and charting connected or uploaded holdings, snapshots and history, returns, tax estimates and goal plans; plans, limits, credits and abuse prevention; logs and backups; legal obligations. No selling, no advertising, no training of models by CA Mode.
- **Categories**: identity (profile name; Google account ID and email), sign-in (PIN hash, wrapped keys, tokens), finances (holdings, net worth, CAS transactions, goals, decisions, profile details, tax slab), chats, technical (cookie, request times, logs).

**Processors and where they are**

| Processor | Job | Data | Where |
| --- | --- | --- | --- |
| OpenRouter and the model hosts it picks | write answers (default) | the question, recent chat, the profile details and portfolio data the answer needs | outside India, mostly US; only hosts that say they keep no prompts unless `OPENROUTER_DATA_COLLECTION=allow` |
| OpenAI | backup answers when OpenRouter fails | the same | outside India (US) |
| Groq | answers, only if a profile selects it | the same | outside India (US) |
| INDmoney, connected brokers | read holdings; fund logos | the user's own connection; fund ids | India |
| logo.dev | stock logos | one ticker per request, the server's address | outside India |
| Google | sign-in (`AUTH_MODE=google`); page fonts | account ID, email, name; the browser's IP for fonts | outside India |
| Plotly CDN (`cdn.plot.ly`) | chart library | the browser's IP | outside India |
| Oracle Cloud Infrastructure | hosting the server, database and on-server backups | everything stored | India (`[[OWNER: confirm region, for example Hyderabad]]`) |
| Cloudflare | Turnstile on sign-up where enabled; Tunnel and Access where used | IP and browser details; with Tunnel, all traffic | global |
| Cloudflare R2 | **not in code yet**: off-site backups planned in batch 5 | — | `[[OWNER: bucket region]]` |
| Error tracking (Sentry or GlitchTip) | **not in code yet**: batch 5 | — | `[[OWNER: service and region]]` |

> **Placeholders for parallel batches.** Batch 5 (off-site backups to R2, Sentry error reports, an unsealed per-answer metrics row) and batch 4 (agent and advice evals) add their notice sentences at the `PLACEHOLDER(batch 5, …)` / `PLACEHOLDER(batch 4, …)` comments in `app/privacy.py`, fill the two "not in code yet" rows above, and bump `POLICY_VERSION`.

**Retention, from the code**

| Data | Kept | Where in the code |
| --- | --- | --- |
| Profile, settings, plan, consents, goals, decisions, profile details, connections | until the profile is deleted (no automatic deletion of unused profiles) | `users.delete_user()` |
| Chats | 30 days after the last message, at most 50 | `chats.CHAT_TTL_MS`, `MAX_CHATS_PER_USER` |
| Answer records | newest 200, none older than 30 days | `agent_runs.KEEP_RUNS` |
| Portfolio snapshots, broker holdings history | the profile's choice (30, 90, 180, 365 days), capped by `SNAPSHOT_RETENTION_DAYS` | `snapshots.prune_snapshots()` |
| CAS holdings | newest 12 statements | `cas.KEEP_STATEMENTS` |
| Investigations | newest 50 | `investigations.KEEP_INVESTIGATIONS` |
| Question counts | today and yesterday | `limits` |
| Browser sessions | 30 days idle; 8 hours for rows bound to no profile | `users.SESSION_MAX_AGE_SECONDS`, `housekeeping.UNBOUND_SESSION_SECONDS` |
| Page-view counts | 90 days, not linked to anyone | `page_views.RETENTION_DAYS` |
| Server backups | newest 14 daily and 5 manual copies | `backup.BACKUP_KEEP`, `BACKUP_MANUAL_KEEP` |
| Backups copied to the operator's Mac | newest 30, pulled twice a day (about two weeks) | `deploy/pull-backups.sh` |
| Server logs | until rotated: five 10 MB files per container | `deploy/docker-compose.yml` `x-logging` |
| Logos | until the server's data is removed; shared, not personal | `logos` |

`tests/test_privacy.py` pins the chat, answer record, CAS, investigation, session, page-view, Mac backup pull and log rotation figures to the code (`test_notice_covers_backups_cloudflare_and_credits` pins the server backup counts), so changing one fails CI until the notice is updated and `POLICY_VERSION` bumped. The question-count window and logos are not pinned.

**Rights, mapped to features**

| Right (DPDP Act) | How |
| --- | --- |
| Access (s. 11) | **Export my data** (`POST /api/users/me/export`): everything except the PIN hash, keys, tokens and Google account ID |
| Correction (s. 12) | the Goals page edits profile details, goals and decisions; the profile name cannot be changed in the app, so the grievance officer handles it |
| Erasure (s. 12) | **Clear saved chats and snapshots**, INDmoney or broker **Disconnect**, **Delete this profile** (`DELETE /api/users/me`); backups keep deleted data until they roll over |
| Withdraw consent (s. 6) | delete the profile; private mode stops saving history |
| Grievance (s. 13) | the grievance officer, `[[OWNER: grievance officer name, email, postal address]]`, reply `[[OWNER: response time per the DPDP Rules]]`, then the Data Protection Board of India |
| Nominate (s. 14) | no in-app feature; by request to the grievance officer |

**Breaches**: the notice commits to telling affected users and the Data Protection Board `[[OWNER: breach notice timeline per the DPDP Rules]]`. There is no breach runbook in the repository yet (see the memo).

**Children**: the notice says CA Mode is for people aged 18 or older, and the consent checkbox now says "I am 18 or older". There is no other age check.

**Not investment advice**: `privacy.ADVICE_DISCLAIMER` is the one wording. It is the last notice section, part of the terms, and shown under every Portfolio Analyzer answer (`/api/session` hands it to the browser). The model's own closing line in the agent prompts is separate.

## Local data and privacy

The full notice is also published at `/privacy` (linked from the sign-in screen and **Your data and privacy**), so it can be read before creating a profile. The app has no third-party analytics or tracking; the only outside requests the browser makes on its own are to Google Fonts and the Plotly CDN (and Cloudflare Turnstile on sign-up when it is switched on).

**Page-view counts.** For profiles that save history, the app adds one to a daily count per page opened (`page_views` table: date, page name, number; nothing about the profile, browser or IP). Counts are kept 90 days, never leave the computer, and are not part of exports or profile deletion because they are not linked to a profile. Read them with `python -m scripts.page_views` (`--days 7`, `--daily`); set `PAGE_VIEWS_ENABLED=false` to stop counting.

The SQLite database at `.data/codemode.sqlite3` (`APP_DATA_DIR`; `/srv/ca-mode/data/codemode.sqlite3` on a hosted copy) holds profiles, chats, INDmoney OAuth tokens, and portfolio snapshots. Each profile sees only its own data. Every table and column, and how each value is protected, is in the [database reference](#database-reference).

```mermaid
flowchart TD
    PIN["PIN"] -->|"scrypt N=2^17"| KP["key from PIN"]
    RC["Recovery code"] -->|"scrypt N=2^17"| KR["key from recovery code"]
    KP -->|"unwraps"| Priv["Profile's X25519 private key<br/>(memory only, per browser session)"]
    KR -->|"unwraps"| Priv
    Pub["Public key (plain)"] -->|"seal"| Sealed[("sealed:v1:...<br/>chats, snapshots, goals,<br/>decisions, profile, runs, CAS")]
    Sched["Snapshot scheduler<br/>(no PIN)"] --> Pub
    Priv -->|"open"| Sealed
    MK["master.key<br/>(outside the database)"] -->|"Fernet"| Enc[("enc:v1:...<br/>INDmoney tokens, session data,<br/>Google email")]
```

- PINs are stored as salted scrypt hashes. Five wrong PINs or recovery codes lock the profile for five minutes.
- **Saved chats, snapshots, goals, decisions, and profile details are locked with your PIN.** Each profile has its own keypair (X25519, via PyNaCl). Its private key is stored only encrypted with a key derived from your PIN, and a second copy with one derived from your recovery code (scrypt N=2^17). The daily snapshot job seals new snapshots with the public key, so it needs no PIN. Reading anything back needs the PIN: nobody else on the computer, and nobody with the database and the master key, can read it.
- After the app restarts, each browser asks for the PIN again ("Welcome back"), because unlocked keys are kept only in memory.
- **Forgot your PIN?** on the unlock screen sets a new PIN with your recovery code and gives you a new code (the old one stops working). It also signs the profile out of every other browser, and their unlocked keys are forgotten. **New recovery code** under **Your data and privacy** replaces a lost code. If both the PIN and the recovery code are lost, the profile's saved history cannot be recovered.
- Profiles from before this version get their keys and a recovery code the next time they enter their PIN; their existing chats, snapshots, and profile details are encrypted at that point. Until then, new snapshots for them are saved unencrypted.
- INDmoney tokens, and the OAuth data held while you sign in to INDmoney, are encrypted (Fernet: AES-128 with HMAC-SHA256) with a master key stored outside the database, at `~/.config/ca-mode/master.key` by default. A copy of `.data/` alone does not reveal them. Existing plaintext tokens are encrypted the first time the app starts. If the key is lost or replaced, stored tokens can't be read: those profiles show as disconnected and need to reconnect INDmoney, and the log shows `stored_secrets_unreadable`.
- **Disconnect** revokes the INDmoney access token and deletes the profile's snapshots; its chats are kept.
- **Delete this profile** (in the profile dialog, confirmed with the PIN) removes the profile with its chats, snapshots, goals, decisions, and INDmoney connection.
- Chats expire 30 days after their last message; each profile keeps at most 50 chats. Expired chats, answer records older than 30 days and snapshots past the retention choice are deleted by a daily sweep, even for a profile that never signs in again.

The PIN is a local lock for people sharing one computer, not internet-grade authentication: a short numeric PIN can be brute-forced offline by someone who has a copy of the database, so use a longer PIN if that matters to you. Profile names, settings, dates, and consent records are not encrypted. Before exposing CA Mode to a network, switch on [Google sign-in](accounts-and-access.md#open-it-to-other-people-google-sign-in) so each person signs in with their own account.

Keep `.env`, `.data/`, and any database backups private; none of them should be committed to Git.

## Brokers and what is stored

Connecting a broker stores only what is needed to read it again: the OAuth tokens and registered client of Zerodha, FYERS, Upstox, Dhan and Groww, or Kotak's login session, all encrypted with the master key; the latest holdings fetched and one holdings record per day, sealed with your PIN like snapshots. Passwords are never seen by CA Mode: you log in on the broker's own site. Tokens and session ids are never exported or shown (the export has each broker's holdings and history under `brokers`). Disconnecting a broker deletes its connection, holdings and history; private mode keeps none of them. INDmoney's tokens are still in `users.indmoney` and its snapshots in `portfolio_snapshots`, as before. The Free plan's 2-broker limit and the broker logos (static icons served from the app) store and share nothing new, so they needed no change to the privacy notice: `POLICY_VERSION` stays 2026-11-06.3, the version that added the daily broker holdings history (2026-11-06.1 added broker connections and 2026-11-06.2 the OAuth tokens). 2026-11-17.2 moved Zerodha and FYERS from a stored MCP session id to OAuth tokens, after both servers began requiring OAuth sign-in.

## Holding logos

To show a logo beside each holding, the server sends your mutual fund ids to INDmoney (which already has your holdings), up to 10 per request, over your own INDmoney connection, then downloads each fund house's image from the address INDmoney gives, which may be another site. INDmoney's stock rows carry INDmoney's own stock id rather than the exchange symbol, so for those the server first asks INDmoney (the same connection, again only ids it already has) for each stock's NSE or BSE symbol. Holdings fetched from a broker already carry the broker's trading symbol, which is used as it is. For stocks it then asks logo.dev for one ticker per request under the server's own key (`LOGO_DEV_TOKEN`); the requests for stocks newly in your holdings go out together just after a snapshot or broker holdings fetch, and logo.dev sees the server's network address, not who you are. Without a key, stocks show a letter. The images and the `logos` table are shared by every profile and are not part of the export, history clearing or profile deletion. Because the cache is shared, a plain link would let one profile ask whether a ticker or fund is cached (and so whether someone on this copy holds it): every `logo` link the app hands out carries `?s=`, an HMAC-SHA256 of the profile id and the key under a key derived from the master key, and `GET /api/logos/{key}` gives a missing or wrong signature the same 404 as a logo that is not cached. Agent tools never return logo links.

## Consent and storage modes

Each profile must accept the privacy notice before it can chat, connect INDmoney, or have snapshots captured. Every acceptance, including a later change of storage settings, is recorded in the `consents` table with the notice version and a timestamp. When the notice changes (`POLICY_VERSION` in `app/privacy.py`), every profile is asked again, and its snapshots pause until it accepts.

- **Save history**: chats and daily snapshots are stored in SQLite as described above.
- **Private mode**: chats are kept only in server memory and disappear when you sign out or the app restarts. No snapshots are captured. Switching to private mode deletes the chats and snapshots already saved for the profile. INDmoney tokens, profile details, goals and decisions are still saved; **Disconnect** removes the tokens, and the Goals page removes the rest.

Under **Your data and privacy** in the profile dialog you can change these choices, read the notice, **Export my data** (a JSON file of your profile details, goals, decisions, consent history, chats, snapshots, and the email address you sign in with, without your PIN hash or tokens; confirmed with your PIN), or **Clear saved chats and snapshots** while keeping the profile and INDmoney connection. Clearing history and changing these choices need the PIN to have been entered in this browser session, because private mode and a shorter retention delete saved history.

In both modes, your messages, recent chat history, the profile details, goals and decisions relevant to the question (with figures calculated from them), and any INDmoney data Portfolio Analyzer reads go to the AI model you select: they stay on this computer with the local model and are sent to OpenRouter, OpenAI or Groq if you pick one of those. A hosted copy answers with OpenRouter by default (which passes the request only to model hosts that say they do not keep or train on prompts) and with OpenAI when OpenRouter fails; it does not run the model on the operator's own machine.

## Database reference

Everything CA Mode keeps is in one SQLite file (WAL mode, so the app and the snapshot scheduler read and write at the same time). There is no vector database and no other datastore.

**Three kinds of value.** Each column is stored one of three ways:

| Kind | Stored as | Readable by |
| --- | --- | --- |
| Plain | the value itself | anyone with the file |
| Encrypted with the master key | `enc:v1:<Fernet token>` (AES-128-CBC with HMAC-SHA256), `app/vault.py` | the app, with `master.key`, which never goes into the database or its backups |
| Sealed with the profile's keys | `sealed:v1:<base64 libsodium sealed box>`, `app/sealing.py` | only that profile, once its PIN or recovery code has unlocked its private key in this browser session |

Each profile has an X25519 keypair. The public key is plain (`users.history_public_key`), so the scheduler can seal new snapshots without the PIN. The private key is stored twice, wrapped with a key derived by scrypt (N=2^17, r=8, p=1) from the PIN (`history_key_pin`) and from the recovery code (`history_key_recovery`), as `scrypt$N$r$p$salt$box` (a NaCl SecretBox). Unlocked private keys live only in server memory, per browser session, which is why everyone enters their PIN again after a restart. Plaintext rows from before a profile had keys pass through unchanged and are sealed the next time it enters its PIN.

### Tables

Profile, session, chat, investigation and CAS statement ids are random 256-bit URL-safe base64 strings, answer run ids are UUIDs, and goal and decision ids are short random strings; times are milliseconds since 1970 (UTC), and `as_of_date` and `day` are local dates (`YYYY-MM-DD`).

```mermaid
erDiagram
    users ||--o| accounts : "Google link"
    users ||--o{ oauth_sessions : "signed in (SET NULL)"
    users ||--o{ consents : accepts
    users ||--o{ chats : owns
    users ||--o{ agent_runs : owns
    chats ||--o{ agent_runs : "chat_id (deleted in code, no FK)"
    users ||--o{ portfolio_snapshots : owns
    users ||--o{ cas_statements : owns
    users ||--o{ investigations : owns
    users ||--o{ financial_goals : owns
    users ||--o{ financial_decisions : owns
    users ||--o| goal_allocations : owns
    users ||--o{ question_counts : "daily count"
```

**`users`**: one row per profile.

| Column | Type | Kind | Holds |
| --- | --- | --- | --- |
| `id` | TEXT, primary key | plain | profile id |
| `display_name` | TEXT, NOCASE | plain | profile name (unique only in local mode) |
| `pin_hash` | TEXT | plain | scrypt hash of the PIN |
| `profile` | TEXT, default `{}` | sealed | profile details (risk appetite, horizon, income and so on) with `updatedAt` |
| `indmoney` | TEXT, default `{}` | master key | INDmoney OAuth: `accessToken`, `refreshToken`, `expiresAt`, `clientId`, `clientSecret`; an empty `{}` stays plain so SQL can test "connected" with `indmoney <> '{}'` |
| `mcp_tools`, `mcp_tools_fetched_at` | TEXT, INTEGER | plain | cached list of INDmoney's read-only tools (names and schemas, nothing personal) and when it was fetched |
| `snapshot_attempted_at` | INTEGER | plain | last scheduled snapshot attempt (for hourly retries) |
| `storage_mode` | TEXT | plain | `device` (save history) or `private` |
| `snapshot_retention_days` | INTEGER | plain | 30, 90, 180 or 365 |
| `plan` | TEXT | plain | `free`, `individual` or `team` |
| `plan_started_at`, `credit_period_start`, `credits_used`, `topup_credits` | TEXT, TEXT, INTEGER, INTEGER | plain | Individual plan credits: when the plan was given, the current month's start, credits used this month, top-up credits left |
| `history_public_key` | TEXT | plain | the profile's X25519 public key |
| `history_key_pin`, `history_key_recovery` | TEXT | wrapped | the private key, wrapped with the PIN and with the recovery code |
| `failed_logins`, `locked_until` | INTEGER | plain | wrong PIN or recovery code count, and the end of a 5-minute lock |
| `created_at`, `updated_at` | INTEGER | plain | times |

**`accounts`**: one Google account per profile (`AUTH_MODE=google`).

| Column | Kind | Holds |
| --- | --- | --- |
| `provider`, `subject` (primary key together) | plain | `google` and Google's account id (`sub`), for lookup; never exported |
| `user_id` | plain, unique | the profile |
| `email` | master key | the Google email address |
| `created_at`, `last_sign_in_at` | plain | when it was linked and last used |

**`oauth_sessions`**: one row per browser session (the `indmoney_session` cookie, and the separate `ca_admin` cookie on the admin page).

| Column | Kind | Holds |
| --- | --- | --- |
| `id` | plain | the cookie value |
| `data` | master key | short-lived state: a Google sign-in in progress (`state`, `nonce`, PKCE verifier), a Google account waiting to create or claim a profile, the admin sign-in (email, time), INDmoney OAuth in progress |
| `updated_at` | plain | last use; a session idle for 30 days is deleted by the scheduler's sweep (or when next read). A row bound to no profile (a Google sign-in in progress, a Google account still to create or claim a profile, an admin session, a signed-out cookie) is deleted after 8 hours idle. Opening the app without a session creates no row |
| `user_id` | plain | the signed-in profile (never set for admin sessions) |

**`consents`**: every acceptance of the privacy notice and every change of storage settings, kept for the life of the profile. Columns: `id` (autoincrement), `user_id`, `policy_version`, `storage_mode`, `snapshot_retention_days`, `accepted_at`, all plain. The newest row decides whether the profile accepted the current notice.

**Profile history**: in each of these tables `data` (or `title` and `messages`) is sealed; the other columns are plain so lists can be sorted, counted and pruned without the PIN.

| Table | One row per | Plain columns | Sealed content | Kept |
| --- | --- | --- | --- | --- |
| `chats` | saved chat | `id`, `user_id` (primary key together), `updated_at`, `expires_at`, `agent_type` | `title`; `messages` (JSON list of turns, each answer with its trace and `runId`) | 30 days after the last message, at most 50 per profile, at most 20 messages each |
| `agent_runs` | chat answer or failed attempt | `id`, `user_id`, `chat_id`, `status`, `created_at` | the run: start of the question, task contract and verdict, recorded events (model and tool calls, token counts, retries, checks), summary; never the answer text | newest 200, none older than 30 days |
| `portfolio_snapshots` | profile and local date | `user_id`, `as_of_date` (primary key together), `captured_at`; `networth_inr` (always empty once sealed) | `{results, errors, networthInr}`: INDmoney's raw `networth_snapshot` and `networth_holdings:<TYPE>` responses | the profile's retention choice (capped by `SNAPSHOT_RETENTION_DAYS`) |
| `cas_statements` | uploaded CAS | `id`, `user_id`, `uploaded_at` | holdings rows in INDmoney's layout and the statement date; never the PDF, password, investor name, PAN, address, contact details or DP/client ids | newest 12 |
| `investigations` | portfolio change investigation | `id`, `user_id`, `kind`, `status`, `created_at`, `updated_at` | the record: snapshots compared, figures, checks, findings | newest 50 |
| `financial_goals` | goal | `id`, `user_id` (primary key together), `created_at`, `updated_at` | name, kind, currency, amounts, dates, assumptions, suitability inputs, `source: user_entered` | at most 10 |
| `financial_decisions` | recorded decision | `id`, `user_id` (primary key together), `created_at`, `updated_at` | text, date, linked goal, `source: user_entered` | at most 50 |
| `broker_connections` | profile and broker | `user_id`, `broker` (primary key together), `status` (`pending`, `connected`, `needs_login`), `session_started_at`, `checked_at`, `holdings_at` | the connection (`session`, master key): the broker's MCP session id, Kotak's login session, or an OAuth broker's tokens and client; `holdings`: the latest holdings fetched, sealed | removed by disconnect, history clearing, private mode and profile deletion |
| `broker_snapshots` | profile, broker and local day | `user_id`, `broker`, `local_date` (primary key together), `captured_at` | `{rows, totalInr}`: that day's holdings and their computed total (no plain value column) | the profile's retention choice, like INDmoney snapshots; removed by broker disconnect, history clearing, private mode and profile deletion (INDmoney disconnect keeps them) |
| `goal_allocations` | profile | `user_id` (primary key), `updated_at` | `{holdingKey: {name, assetType, broker, goals: {goalId: pct}, generalWealthPct}}` | one row |

**Counts not tied to history**

| Table | Primary key | Columns (all plain) | Kept |
| --- | --- | --- | --- |
| `question_counts` | `user_id`, `day` | `questions`: answered questions on a local day, for the Free plan's daily cap | today and yesterday |
| `logos` | `key` | `status` (`found`, `missing`, `failed`), `file`, `checked_at`: which holding logos are on disk under `<APP_DATA_DIR>/logos/`; public images shared by every profile, not linked to a profile, not exported, not cleared with history or profile deletion; each profile's links to them are signed (see "Holding logos") | until the server's data is removed |
| `page_views` | `day`, `route` | `views`: how often each app page was opened; no profile, session, IP or browser | 90 days |

`chats_legacy` appears only in databases from before profiles existed: the old chats, adopted by the first profile that signs in from the same browser.

### Relationships, indexes and changes

- Every table above that has `user_id` references `users(id)` with `ON DELETE CASCADE` (foreign keys are switched on for each connection), so deleting a profile deletes everything it owns. The exceptions are `oauth_sessions`, whose `user_id` is set to NULL (profile deletion deletes the profile's sessions in code first), and `page_views`, which is not linked to anyone.
- Indexes serve each profile's newest-first lists: `chats(user_id, updated_at DESC)`, `consents(user_id, id DESC)`, `cas_statements(user_id, uploaded_at DESC)`, `investigations(user_id, created_at DESC)`, `agent_runs(user_id, created_at DESC)`.
- `app/db.py` creates missing tables at startup and adds columns introduced later (`_ADDED_USER_COLUMNS`) in place; there is no separate migration tool. Writes that must not race (PIN lockouts, the daily question count, goal limits, allocations) run in `BEGIN IMMEDIATE` transactions.

### Why no vector database

The data is exact and structured: amounts, dates, holdings and statuses that are read by profile, date and type, and figures are computed in code with `Decimal`, never estimated by a model. A vector database finds text that is roughly similar, which would not help here, and an extra store would be one more place holding personal data. The context the assistant gets is picked by keyword rules (`context.retrieve_context()`), not embeddings.

### Outside the database

| Where | What |
| --- | --- |
| `~/.config/ca-mode/master.key` (`APP_MASTER_KEY_FILE`; `/srv/ca-mode/key/master.key` hosted) | the Fernet master key; never copied into backups |
| `BACKUP_DIR` (`~/ca-mode-backups`; `/srv/ca-mode/backups` hosted) | daily database copies, newest 14; [`deploy/pull-backups.sh`](hosting.md#backups-and-the-master-key) copies a server's to the Mac (newest 30) |
| Server memory, lost on restart | unlocked private keys per session (dropped when their session row is gone or idle past 30 days), private-mode chats, rate-limit counters, INDmoney fund figures (6-hour cache) |
| `/srv/ca-mode/caddy` (hosted with Caddy) | the site's Let's Encrypt certificate |
| The browser | the `indmoney_session` and `ca_admin` cookies (HttpOnly); theme, agent and model choice in `localStorage` (`code-mode-theme`, `ca-mode-agent`, `ca-mode-provider`) |

Never stored anywhere: the PIN or recovery code themselves (only hashes and wrapped keys), CAS PDFs and their passwords, and anything the assistant infers from a chat.

## Backups

While the app runs, it backs up the database once a day to `~/ca-mode-backups` (`BACKUP_DIR`) and keeps the last 14. **Back up now** under **Your data and privacy** makes one immediately. With the [admin page](accounts-and-access.md#admin-page) on (`ADMIN_EMAILS` set), backups are the operator's job: the profile dialog hides them, `/api/backups` returns 404 to profiles, and **Back up now** is on `/admin` instead, so nobody else sees the server's backup folder or backs up every profile's data. Backups use SQLite's online backup API, so they are consistent while the app is running, and each is checked with SQLite's integrity check before it is kept.

- Chats, snapshots, and profile details in a backup stay sealed with each profile's PIN, so the file is safe to copy to an external drive or cloud folder. Point `BACKUP_DIR` there for copies that survive losing this disk.
- The master key (`~/.config/ca-mode/master.key`) is never copied into backups, because keeping it beside the database would undo the token encryption. Losing it only means reconnecting INDmoney; keep a copy in a password manager if you want to avoid that.
- Keep your recovery code too: a restored profile unlocks with the PIN it had when the backup was made.

```bash
python -m scripts.backup list                 # backups, newest first
python -m scripts.backup verify FILE          # integrity check and row counts
python -m scripts.backup restore FILE         # stop the app first; the current database is moved aside, not deleted
```
