"""Data-storage consent, per-profile storage mode, export, and history clearing.

A profile must accept the current ``POLICY_VERSION`` notice before it can chat,
connect INDmoney, or have snapshots captured. Every acceptance, including a later
change of storage mode or retention, appends a row to ``consents``, so the table
is a record of what each profile agreed to and when. Bump ``POLICY_VERSION``
whenever ``NOTICE`` changes what is stored or shared; every profile is then asked
again, and the scheduler pauses their snapshots until they accept. Wording fixes
that only make the notice more accurate (such as describing added encryption) do
not need a bump.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from . import accounts, chats, users
from .db import connect_db

# 2026-10-17.1: anonymous daily counts of which app pages are opened, kept on this computer.
# 2026-10-17.2: a record of the steps behind each chat answer (agent_runs), for the Activity page.
# 2026-10-21.1: CA Mode may run on a server, with Ollama on another computer the operator controls.
# 2026-10-21.2: optional usage limits (daily question counts, in-memory rate limits, Turnstile on sign-up).
# 2026-10-21.3: Google sign-in (AUTH_MODE=google) stores the Google account id and email address.
# 2026-10-22.1: each profile's plan (Free, Individual or Team) is stored with it.
# 2026-10-22.2: the operator's admin page (admin.py) and what it shows.
# 2026-10-26.1: answer records keep the figures CA Mode calculated for an analysis (analysis_tools).
# 2026-11-06.1: broker connections (Zerodha) and the holdings fetched from them.
# 2026-11-06.3: a daily history of each broker's holdings, kept for the snapshot retention period.
# 2026-11-10.1: daily database backups, Cloudflare in front of a hosted copy, monthly credits and the
# in-progress question marker.
# 2026-11-12.1: the mutual fund transactions from a detailed CAS (folio numbers replaced by a code) and the
# daily download of AMFI's public NAV file.
# 2026-11-13.1: the benchmark NAV history downloaded from mfapi.in.
# 2026-11-13.2: the optional income-tax slab profile field (mutual fund tax estimates).
# 2026-11-17.1: holding logos (tickers sent to logo.dev, fund ids to INDmoney, shared logo files).
# 2026-11-17.2: Zerodha and FYERS sign in with OAuth, so their tokens are kept like Upstox's, not a session id.
# 2026-12-02.1: a hosted copy answers with an AI company's API (OpenRouter, with OpenAI as the backup), not a model on
# the operator's own machine.
# 2026-12-03.1: launch notice for the DPDP Act 2023: who the data fiduciary is, purposes, processors and cross-border
# transfer, retention per kind of data, rights and grievance, breaches, children, server logs, backups copied to the
# operator's computer, and that answers are not investment advice.
POLICY_VERSION: Final = "2026-12-03.1"

# Every value the owner still has to fill in carries this marker, so ``grep -rnF '[[OWNER:' app docs`` lists them all.
# DRAFT FOR LEGAL REVIEW: nothing in this notice is legal advice; have it reviewed before a public launch.
DATA_FIDUCIARY: Final = "[[OWNER: legal entity name]], [[OWNER: registered address]]"
HOSTED_SITE: Final = "[[OWNER: hosted site address]]"
GRIEVANCE_OFFICER: Final = (
    "[[OWNER: grievance officer name]], [[OWNER: grievance email address]], [[OWNER: postal address]]"
)
GRIEVANCE_RESPONSE: Final = "[[OWNER: response time required by the DPDP Rules, for example within N days]]"
BREACH_TIMELINE: Final = "[[OWNER: breach notice timeline required by the DPDP Rules]]"

# The one wording for "this is not investment advice", shown in the notice (so on sign-up and /privacy), on /terms
# and under each Portfolio Analyzer answer (``/api/session`` hands it to the browser). The model's own closing line
# in the agent prompts is separate and is not changed here.
ADVICE_DISCLAIMER: Final = (
    "CA Mode is not registered with SEBI as an investment adviser or a research analyst. Its answers are general "
    "information and education, not personalised investment advice or a recommendation to buy, sell or hold "
    "anything."
)

StorageMode = Literal["device", "private"]
RetentionDays = Literal[30, 90, 180, 365]

NOTICE: Final = (
    {
        "title": "Who is responsible for your data",
        "body": (
            f"For the hosted copy of CA Mode at {HOSTED_SITE}, the data fiduciary under India's Digital Personal Data "
            f"Protection Act, 2023 is {DATA_FIDUCIARY}. It decides why and how your personal data is used and is "
            "answerable to you for it. Where you run CA Mode on your own computer, or someone else hosts a copy for "
            "you, whoever runs that copy decides what happens to the data in it, and this notice describes what "
            "the app itself does."
        ),
    },
    {
        "title": "Why your data is used",
        "body": (
            "CA Mode uses your data only to: create and secure your profile and sign you in; answer your questions; "
            "read, value and chart the holdings you connect or upload, keep the daily snapshots and history you ask "
            "for, and work out returns, tax estimates and goal plans from them; apply your plan, its limits and "
            "credits, and stop abuse; keep the service running and recover it after a failure (logs and backups); "
            "and meet a legal obligation. The kinds of data are: who you are (profile name and, with Google sign-in, "
            "your Google account ID and email address); how you sign in (a hash of your PIN, your encrypted keys "
            "and connection tokens); your finances (holdings, net worth, transactions from a CAS statement, goals, "
            "decisions, optional profile details and income-tax slab); what you write (your chats); and technical "
            "data (your cookie, request times and logs). CA Mode does not sell your data, does not show "
            "advertising, and does not use your data to train AI models."
        ),
    },
    {
        "title": "What is saved, and where",
        "body": (
            "Everything below is saved on the computer that runs CA Mode: this computer, or the server your team "
            "hosts it on. Your profile name, a scrypt hash of your PIN, the optional profile details (including an optional income-tax slab, used only to estimate tax on mutual fund gains), savings goals and decisions you "
            "enter yourself, your INDmoney connection tokens and, with Google sign-in, your Google account ID and "
            "email address. CA Mode never saves details the assistant infers "
            "from your chats. If you choose to save history: your chats (each kept 30 days after its last message, "
            "at most 50) and a daily snapshot of your INDmoney net worth, allocation and holdings for the retention "
            "period you pick, the holdings from any CAS statement you upload (the last 12; never the PDF, its "
            "password, or your name, PAN or contact details; from a detailed CAMS or KFintech statement also the mutual fund transactions, with the date, type, amount, units and NAV of each, so returns can be worked out, with each folio number replaced by a code only your profile can produce, never the folio number itself), and the portfolio change investigations you run (the "
            "last 50: the snapshots compared, the figures computed from them, the checks and the result), and a record of the steps behind each chat answer (the last 200, none older than 30 days: the start of your question, which data was read and a short preview of it, the figures CA Mode calculated from it, the checks on the answer and how long each step took; never the answer itself or your PIN, tokens or PAN). Everything is in a SQLite file readable only by the account that runs CA Mode. INDmoney "
            "tokens are encrypted with a key kept outside that file."
        ),
    },
    {
        "title": "Locked with your PIN",
        "body": (
            "Your saved chats, answer records, portfolio snapshots, investigations, CAS holdings, profile details, goals and decisions are encrypted with a key that only your PIN or "
            "your recovery code can unlock. Other profiles, and anyone with a copy of the database, "
            "cannot read them. Whoever runs a hosted copy could change the app to capture your PIN, so only use one "
            "run by someone you trust. After the app restarts you enter your PIN again. If you forget your PIN, your recovery "
            "code lets you set a new one. If you lose both, your saved history cannot be recovered by anyone."
        ),
    },
    {
        "title": "Backups",
        "body": (
            "Once a day CA Mode copies its whole SQLite file into a backup folder on the same computer or server "
            "(by default ca-mode-backups in the home folder of the account that runs it), and whoever runs it can "
            "also make a copy by hand, for example before an update. By default the last 14 daily copies and the "
            "last 5 copies made by hand are kept; older ones are deleted. Each copy is readable only by the account "
            "that runs CA Mode and holds the same data as the database, so your saved history in it is still "
            "locked with your PIN. The key that encrypts INDmoney and broker tokens is never copied into a backup. "
            "Because earlier copies are kept, something you delete (a chat, your history, or your whole profile) "
            "can remain in a backup until newer copies replace it: about two weeks for daily copies, and until five "
            "newer ones are made for a copy made by hand. Whoever runs a hosted copy may also copy its backups to a "
            "computer of their own over a private network, twice a day, keeping the last 30 there, so something "
            "you delete can stay in those copies for about two more weeks; they are just as locked with your PIN. "
            "Backups are not part of your export."
        ),
    },
    # PLACEHOLDER(batch 5, off-site backups): when Litestream or another off-site copy to Cloudflare R2 ships,
    # add here where it is stored (bucket region), how long it keeps deleted data, and that it stays PIN-locked;
    # add Cloudflare R2 to "Who handles your data for CA Mode" and to the retention list; bump POLICY_VERSION.
    {
        "title": "Signing in with Google",
        "body": (
            "Where CA Mode is set up for Google sign-in, Google tells CA Mode your Google account ID, email address, "
            "whether it is verified, and your name. CA Mode keeps the account ID and email address (the address "
            "encrypted with the same key as INDmoney tokens) to know which profile is yours, and uses your name only "
            "to suggest a profile name; it never sees your Google password and has no access to your Gmail, Drive, "
            "contacts or anything else in your Google account. Google learns that you signed in to CA Mode, under "
            "Google's own privacy policy. Signing in does not unlock your saved history: your PIN still does. The "
            "account link is part of your export and is deleted with your profile."
        ),
    },
    {
        "title": "What whoever runs CA Mode can see",
        "body": (
            "Where an admin page is turned on, the people who run this copy can see a list of profiles with each "
            "one's name, Google email address, plan, the number of questions asked today, the credits used this "
            "month, when it was created and "
            "last used, whether it accepted this notice, whether INDmoney is connected and when the last snapshot "
            "was taken, and whether its PIN is locked after wrong guesses. From that page they can change your plan, "
            "clear a PIN lock, sign your profile out on every device, or delete your profile and everything it owns. "
            "The admin page cannot open your PIN-locked history: your chats, goals, decisions, profile details and "
            "portfolio snapshots are not shown there."
        ),
    },
    {
        "title": "Where your questions go",
        "body": (
            "To answer you, your message, recent chat history, and the profile details, goals and decisions that bear on "
            "your question (with figures calculated from them) go to the AI provider this copy of CA Mode uses, or the "
            "one you select, along with any INDmoney or snapshot data Portfolio Analyzer reads for that answer. A hosted "
            "copy answers with an AI company's API, not a computer of whoever runs it: OpenRouter by default, and OpenAI "
            "when OpenRouter fails, so the same data then goes to OpenAI for that answer. OpenRouter passes it on to one "
            "of the companies that host the model, and (unless whoever runs the copy turns this off) only to hosts "
            "that say they do not keep or train on it. With "
            "OpenRouter, OpenAI or Groq it is sent to that company and handled under its own data policy. Each message is first labelled (finance or not, needs your "
            "account data or not) by the same provider. Only where whoever runs CA Mode sets it up with Ollama does the "
            "model run on a computer they control (this computer, for a copy on your own computer), and then nothing is "
            "sent to an AI company. Portfolio Analyzer reads from INDmoney with read-only access and cannot trade or "
            "move money."
        ),
    },
    {
        "title": "Private mode",
        "body": (
            "Chats are kept in memory only and are gone when you sign out or the app restarts. No portfolio snapshots "
            "are taken, CAS statements cannot be uploaded, investigations and answer records are not saved, and switching "
            "to private mode deletes the chats, answer records, snapshots, investigations and CAS holdings already "
            "saved for this profile. "
            "Your INDmoney connection tokens, profile details, goals and decisions are still saved; disconnect INDmoney "
            "or remove your saved goals and decisions on the Goals page to delete them."
        ),
    },
    {
        "title": "In your browser",
        "body": (
            "CA Mode sets one cookie, which keeps this browser signed in to your profile (and, during Google sign-in, "
            "ties Google's answer to this browser), and remembers your theme, "
            "agent and model choice in this browser. It has no advertising and no third-party analytics or tracking. "
            "Pages load fonts from Google Fonts and the chart library from cdn.plot.ly, so those services see this "
            "computer's IP address when the app opens."
        ),
    },
    {
        "title": "Hosted copies and Cloudflare",
        "body": (
            "A hosted copy may be reached through Cloudflare Tunnel and protected by Cloudflare Access. Then every "
            "request between your browser and CA Mode passes through Cloudflare, which decrypts it on its network to "
            "pass it on, so it can see what you send and receive, including your chats and portfolio figures. Access "
            "asks you to sign in (for example with your work email) before the app opens and sets its own sign-in "
            "cookie; Cloudflare keeps records of those sign-ins and requests under its own privacy policy. A copy "
            "served without Cloudflare, or one running on your own computer, does not send anything through it."
        ),
    },
    {
        "title": "Public fund data",
        "body": (
            "Once a day CA Mode downloads the public file of mutual fund NAVs that AMFI (amfiindia.com) publishes, "
            "to value your funds at the latest NAV. The request is the same for everyone and sends nothing about "
            "you. To compare your funds with an index, it also downloads the public NAV history of five index and "
            "liquid funds from mfapi.in and adds each day's NAV from the AMFI file. Those requests name only those "
            "five funds and send nothing about you or your holdings. The NAVs are stored in the same SQLite file, are "
            "not linked to any profile, and are not part of your export."
        ),
    },
    {
        "title": "Logos",
        "body": (
            "To show a logo beside each holding, the server asks for it. For mutual funds it asks INDmoney, which "
            "already has your holdings: the ids of your funds go to INDmoney, up to 10 in one request, using your "
            "own INDmoney connection. The fund house's image is then downloaded from the address INDmoney gives, "
            "which may be another site. For stocks it asks logo.dev, one ticker per request, under this server's "
            "own key. The requests for stocks newly in your holdings go out together just after your snapshot "
            "or broker holdings are fetched, so that service could tell they belong together, but it sees this server's "
            "network address, not who you are. The images are kept on the server and shared by every profile; "
            "each profile's links to them are signed, so another profile cannot use them to see what you hold. "
            "The images are not part of your export, and clearing your history or deleting your profile does not "
            "remove them. If this copy has no such key, stocks show a letter instead of a logo."
        ),
    },
    {
        "title": "Page-view counts",
        "body": (
            "If you save history, CA Mode adds one to a daily count each time you open one of its "
            "pages, such as Goals or Portfolio Overview. Only the date, the page name and the number are stored: not "
            "your profile, what you typed, which chat or investigation you opened, your IP address or your browser. "
            "The counts stay in the same SQLite file for 90 days, are never sent anywhere, and can be read by whoever "
            "runs CA Mode. Because they are not linked to you, they are not part of your export and "
            "are not removed when you clear history or delete your profile. Private mode is never counted."
        ),
    },
    {
        "title": "Usage limits",
        "body": (
            "A copy of CA Mode shared with other people may limit how much it can be used; a copy for one computer "
            "has no limits unless whoever runs it sets them. Your profile's plan (Free, Individual or Team) is stored "
            "with it, changed only by whoever runs this copy, and is part of your export; the daily question limit "
            "applies only to the Free plan. With a daily question limit, the number of questions "
            "your profile asked today and yesterday is stored (never what you asked); it is not part of your export "
            "and is deleted with your profile. With request rate limits, the times of recent requests from your IP "
            "address and profile are kept in memory only, for about an hour at most, and never saved. While one of "
            "your questions is being answered, a marker that it is in progress (your profile, the day and the time) "
            "is stored and removed when the answer finishes or fails. On a plan with monthly credits (the Individual "
            "plan), the day the plan started, the credits used in the current month and any top-up credits left are "
            "stored with your profile; an answered question uses credits by the number of model tokens it took "
            "(never what you asked). These counts are not part of your export and are deleted with your profile. "
            "If sign-up includes a "
            "Cloudflare Turnstile check, the sign-up form loads it from challenges.cloudflare.com, which sees your "
            "IP address and browser details to tell people from bots."
        ),
    },
    {
        "title": "Broker connections",
        "body": (
            "You can connect a broker that runs its own hosted MCP server: Zerodha, FYERS, Kotak Neo, Upstox, Dhan "
            "or Groww. You log in on the broker's own site (or scan its QR code in its app), so CA Mode never sees "
            "your broker password. For Kotak Neo it keeps the encrypted login session the broker issues (the client "
            "code you type is not kept). For Zerodha, FYERS, Upstox, Dhan and Groww it keeps the OAuth access "
            "token and refresh token the broker issues and the sign-in registration CA Mode made with it, encrypted "
            "with your server's key; tokens are never exported, never shown and never sent to the AI model. If you "
            "save history, the latest holdings fetched from a broker are also kept, sealed under your PIN key, so "
            "they can still be shown after the login ends, and once a day while the login works (or when you refresh) the holdings and their "
            "total are added to a daily history, sealed the same way and kept for your snapshot retention period, "
            "which draws the combined net worth history; none of this is saved in private mode. Only read-only "
            "tools are used: CA Mode cannot place or change an order. When Portfolio Analyzer reads broker data for "
            "an answer, it goes to the AI model you select, like INDmoney data. Disconnecting removes the session or "
            "tokens, the saved holdings and that broker's holdings history (CA Mode cannot revoke a token at the broker, so also remove CA Mode in "
            "the broker's own app list if you want that), clearing your history or switching to private mode "
            "removes the saved holdings and holdings history, and deleting your profile removes everything. Answer records keep their "
            "usual short, capped previews of what was read until the chat or history is cleared; disconnecting a "
            "broker does not delete them."
        ),
    },
    {
        "title": "Server logs",
        "body": (
            "The server writes a log of what it does: the time, the network address each request came from, the "
            "address of each page or API request (without the part after a question mark, which can carry sign-in "
            "codes) and its result, the profile id for some events, and error details. It does not log your chats, PIN, recovery code, tokens or "
            "PAN, though an error message can quote part of what INDmoney, a broker or the AI provider answered. Logs stay on the server and are overwritten as they fill (at most five files of 10 MB each per "
            "part of the app), which usually takes days to weeks. Whoever runs CA Mode can read them to fix "
            "problems."
        ),
    },
    # PLACEHOLDER(batch 5, error tracking): this copy sends no error reports to an outside service today. When Sentry
    # (or self-hosted GlitchTip) ships, add a section here naming the service, its region, what a report holds
    # (exception type, stack and route; never request bodies, prompts or tool results) and how long it keeps them;
    # add it to "Who handles your data for CA Mode"; bump POLICY_VERSION.
    # PLACEHOLDER(batch 5, answer metrics): if a per-answer metrics row is stored unsealed (time, tokens, cost, error
    # code), describe it here: its columns, that it is not PIN-locked, who can see it and how long it is kept.
    # PLACEHOLDER(batch 4, agent and advice evals): add any sentence batch 4 proposes about how answers are checked
    # against the advice boundary (for example nightly evals on synthetic data, never on real profiles).
    {
        "title": "Who handles your data for CA Mode",
        "body": (
            "These companies process data for CA Mode, each only for the job named: OpenRouter and the model hosts it "
            "chooses (by default only hosts that say they do not keep or train on what they are sent), OpenAI as the "
            "backup, and Groq if you select it, to write answers; INDmoney and the brokers you connect, which you "
            "already use, to read your holdings and fund logos over your own connection; logo.dev, to send stock "
            "logos (a ticker only); Google, to sign you in where Google sign-in is used, and for the page fonts; "
            "Plotly's CDN for the chart library; Oracle Cloud, whose servers in India host the hosted copy and its "
            "backups; and Cloudflare, for the sign-up bot check where it is switched on, and in front of a copy "
            "served through Cloudflare Tunnel. No error reports are sent to an outside error-tracking service."
        ),
    },
    {
        "title": "Data sent outside India",
        "body": (
            "The hosted copy stores your data on servers in India. To answer you, your question and the data it needs "
            "go to OpenRouter, its model hosts, OpenAI or Groq, which are outside India, mostly in the United States. "
            "Google, Cloudflare, logo.dev and Plotly also work from outside India. Each receives only what is "
            "described above."
        ),
    },
    {
        "title": "How long each kind of data is kept",
        "body": (
            "Your profile, its settings, plan, consent records, goals, decisions, profile details and connections: "
            "until you delete the profile (there is no automatic deletion of a profile that stops being used). "
            "Chats: 30 days after the last message, at most 50. Answer records: the last 200, none older than "
            "30 days. Portfolio snapshots and broker holdings history: the period you pick (30, 90, 180 or 365 days), "
            "or less if whoever runs the copy sets a shorter limit. CAS holdings: the last 12 statements. "
            "Investigations: the last 50. Question counts: today and yesterday. Browser sign-in sessions: 30 days "
            "after last use (8 hours for a sign-in that never reached a profile). Page-view counts: 90 days, with "
            "nothing about you. Backups and logs: as described above. A daily sweep deletes what has expired, even "
            "if you never sign in again."
        ),
    },
    {
        "title": "Your rights",
        "body": (
            "From your profile you can change these choices at any time, and you can use your rights under the "
            "DPDP Act yourself: to see your data, choose Export my data (a file of everything stored for your profile "
            "except your PIN hash, keys, tokens and Google account ID); to correct it, edit your profile details, goals and decisions "
            "on the Goals page; to erase it, clear your saved history, disconnect INDmoney or a broker, or delete "
            "the profile and everything stored for it; to withdraw consent, delete the profile (CA Mode cannot work "
            "without the data it needs to answer you). Anything a button cannot do, such as renaming your profile, "
            "or naming someone (a nominee) to use these rights for you if you die or cannot act, ask the grievance "
            "officer below."
        ),
    },
    {
        "title": "Grievance officer",
        "body": (
            f"Questions or complaints about your data go to {GRIEVANCE_OFFICER}. You will get a reply "
            f"{GRIEVANCE_RESPONSE}. If you are not satisfied with the reply, you can complain to the Data Protection "
            "Board of India."
        ),
    },
    {
        "title": "If there is a breach",
        "body": (
            "If your personal data is exposed, lost or changed without permission, CA Mode will tell you and the "
            f"Data Protection Board of India {BREACH_TIMELINE}: what happened, which of your data it affects, "
            "what has been done about it, and what you can do to protect yourself."
        ),
    },
    {
        "title": "Children",
        "body": (
            "CA Mode is for people aged 18 or older. Do not create a profile for anyone younger. If we learn that a "
            "profile belongs to a child, it is deleted with everything stored for it."
        ),
    },
    {
        "title": "Not investment advice",
        "body": ADVICE_DISCLAIMER + (
            " Check anything important yourself, or with a SEBI-registered adviser, before you act on it."
        ),
    },
)


class StaleNoticeError(Exception):
    """The client accepted a notice version that is no longer current."""


class ConsentRequest(BaseModel):
    """The notice version the user read and the storage choices they made."""

    model_config = ConfigDict(extra="forbid")

    policyVersion: str
    storageMode: StorageMode
    snapshotRetentionDays: RetentionDays = 365


def latest_consent(user_id: str) -> dict[str, Any] | None:
    with connect_db() as connection:
        row = connection.execute(
            "SELECT policy_version, storage_mode, snapshot_retention_days, accepted_at FROM consents "
            "WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "policyVersion": row["policy_version"], "storageMode": row["storage_mode"],
        "snapshotRetentionDays": row["snapshot_retention_days"], "acceptedAt": row["accepted_at"],
    }


def has_current_consent(user_id: str) -> bool:
    consent = latest_consent(user_id)
    return consent is not None and consent["policyVersion"] == POLICY_VERSION


def privacy_state(user: dict[str, Any]) -> dict[str, Any]:
    """Return the notice, whether it still needs accepting, and the profile's current choices."""
    consent = latest_consent(user["id"])
    return {
        "policyVersion": POLICY_VERSION,
        "notice": list(NOTICE),
        "consentRequired": consent is None or consent["policyVersion"] != POLICY_VERSION,
        "acceptedAt": consent["acceptedAt"] if consent else None,
        "storageMode": user["storageMode"],
        "snapshotRetentionDays": user["snapshotRetentionDays"],
    }


def _delete_saved_history(connection: Any, user_id: str) -> None:
    connection.execute("DELETE FROM chats WHERE user_id = ?", (user_id,))
    connection.execute("DELETE FROM portfolio_snapshots WHERE user_id = ?", (user_id,))
    connection.execute("DELETE FROM cas_statements WHERE user_id = ?", (user_id,))
    connection.execute("DELETE FROM investigations WHERE user_id = ?", (user_id,))
    connection.execute("DELETE FROM agent_runs WHERE user_id = ?", (user_id,))
    connection.execute("DELETE FROM broker_snapshots WHERE user_id = ?", (user_id,))
    # Broker connections stay (the login is not history); the holdings fetched through them go.
    connection.execute("UPDATE broker_connections SET holdings = NULL, holdings_at = NULL WHERE user_id = ?", (user_id,))
    connection.execute("UPDATE users SET snapshot_attempted_at = 0 WHERE id = ?", (user_id,))


def record_consent(user: dict[str, Any], choice: ConsentRequest) -> None:
    """Record acceptance of the current notice and apply the chosen storage settings.

    Choosing private mode deletes the profile's saved chats and snapshots. Changing
    mode in either direction drops in-memory private chats. Raises
    ``StaleNoticeError`` if ``choice`` names an older notice than the current one.
    """
    if choice.policyVersion != POLICY_VERSION:
        raise StaleNoticeError("The privacy notice has changed. Review it again.")
    with connect_db() as connection:
        connection.execute(
            "INSERT INTO consents(user_id, policy_version, storage_mode, snapshot_retention_days, accepted_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user["id"], POLICY_VERSION, choice.storageMode, choice.snapshotRetentionDays, users.now_ms()),
        )
        connection.execute(
            "UPDATE users SET storage_mode = ?, snapshot_retention_days = ?, updated_at = ? WHERE id = ?",
            (choice.storageMode, choice.snapshotRetentionDays, users.now_ms(), user["id"]),
        )
        if choice.storageMode == "private":
            _delete_saved_history(connection, user["id"])
    if choice.storageMode != user["storageMode"]:
        chats.forget_private_chats(user["id"])


def clear_history(user_id: str) -> None:
    """Delete the profile's chats (saved and in-memory) and snapshots, keeping the profile and connection."""
    with connect_db() as connection:
        _delete_saved_history(connection, user_id)
    chats.forget_private_chats(user_id)


def export_data(
    user: dict[str, Any],
    snapshots: list[dict[str, Any]],
    cas_statements: list[dict[str, Any]] | None = None,
    investigations: list[dict[str, Any]] | None = None,
    saved_context: dict[str, list[dict[str, Any]]] | None = None,
    agent_runs: list[dict[str, Any]] | None = None,
    brokers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return everything stored for the profile except its PIN hash, keys, INDmoney tokens and account id.

    ``user["keys"]`` must be unlocked; ``snapshots`` are the profile's decrypted snapshots.
    """
    with connect_db() as connection:
        consent_rows = connection.execute(
            "SELECT policy_version, storage_mode, snapshot_retention_days, accepted_at FROM consents "
            "WHERE user_id = ? ORDER BY id", (user["id"],),
        ).fetchall()
    return {
        "exportedAt": users.now_ms(),
        "profile": {"displayName": user["displayName"], "fields": users.profile_fields(user, user["keys"])},
        "account": accounts.account_for_user(user["id"]),
        "settings": {"storageMode": user["storageMode"], "snapshotRetentionDays": user["snapshotRetentionDays"]},
        "plan": user["plan"],
        "indmoneyConnected": users.has_indmoney_tokens(user["indmoney"]),
        "consents": [
            {"policyVersion": row["policy_version"], "storageMode": row["storage_mode"],
             "snapshotRetentionDays": row["snapshot_retention_days"], "acceptedAt": row["accepted_at"]}
            for row in consent_rows
        ],
        "chats": chats.export_chats(user),
        "snapshots": snapshots,
        "casStatements": cas_statements or [],
        "investigations": investigations or [],
        "agentRuns": agent_runs or [],
        "brokers": brokers or [],
        "goals": (saved_context or {}).get("goals", []),
        "decisions": (saved_context or {}).get("decisions", []),
        "goalAllocations": (saved_context or {}).get("goalAllocations", []),
    }
