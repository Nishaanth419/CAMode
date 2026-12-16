"""SQLite connection, schema, and migrations for CA Mode's local data."""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger("ca_mode.db")

DATA_DIR = Path(os.getenv("APP_DATA_DIR", Path(__file__).resolve().parent.parent / ".data"))
DATABASE_PATH = DATA_DIR / "codemode.sqlite3"

# The ``users`` columns, shared by the schema and ``_drop_unique_display_name``'s rebuild.
_USERS_COLUMNS = """(
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL COLLATE NOCASE,
    pin_hash TEXT NOT NULL,
    profile TEXT NOT NULL DEFAULT '{}',
    indmoney TEXT NOT NULL DEFAULT '{}',
    mcp_tools TEXT,
    mcp_tools_fetched_at INTEGER,
    snapshot_attempted_at INTEGER NOT NULL DEFAULT 0,
    storage_mode TEXT NOT NULL DEFAULT 'device',
    snapshot_retention_days INTEGER NOT NULL DEFAULT 365,
    plan TEXT NOT NULL DEFAULT 'free',
    plan_started_at TEXT,
    credit_period_start TEXT,
    credits_used INTEGER NOT NULL DEFAULT 0,
    topup_credits INTEGER NOT NULL DEFAULT 0,
    history_public_key TEXT,
    history_key_pin TEXT,
    history_key_recovery TEXT,
    folio_salt TEXT,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
)"""

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS users {users_columns};
    CREATE TABLE IF NOT EXISTS oauth_sessions (
        id TEXT PRIMARY KEY,
        data TEXT NOT NULL,
        updated_at INTEGER NOT NULL,
        user_id TEXT REFERENCES users(id) ON DELETE SET NULL
    );
    CREATE TABLE IF NOT EXISTS chats (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        messages TEXT NOT NULL,
        updated_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        agent_type TEXT NOT NULL DEFAULT 'portfolio',
        PRIMARY KEY (user_id, id)
    );
    CREATE INDEX IF NOT EXISTS chats_by_user_update ON chats(user_id, updated_at DESC);
    CREATE TABLE IF NOT EXISTS portfolio_snapshots (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        as_of_date TEXT NOT NULL,
        captured_at INTEGER NOT NULL,
        networth_inr REAL,
        data TEXT NOT NULL,
        PRIMARY KEY (user_id, as_of_date)
    );
    CREATE TABLE IF NOT EXISTS consents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        policy_version TEXT NOT NULL,
        storage_mode TEXT NOT NULL,
        snapshot_retention_days INTEGER NOT NULL,
        accepted_at INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS consents_by_user ON consents(user_id, id DESC);
    CREATE TABLE IF NOT EXISTS cas_statements (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        uploaded_at INTEGER NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS cas_statements_by_user ON cas_statements(user_id, uploaded_at DESC);
    CREATE TABLE IF NOT EXISTS broker_connections (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        broker TEXT NOT NULL,
        session TEXT NOT NULL DEFAULT '{{}}',
        status TEXT NOT NULL,
        session_started_at INTEGER NOT NULL,
        checked_at INTEGER,
        holdings TEXT,
        holdings_at INTEGER,
        PRIMARY KEY (user_id, broker)
    );
    CREATE INDEX IF NOT EXISTS broker_connections_by_user ON broker_connections(user_id);
    -- One sealed row per profile, broker and local day (broker_history.py): holdings rows and the computed total.
    CREATE TABLE IF NOT EXISTS broker_snapshots (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        broker TEXT NOT NULL,
        local_date TEXT NOT NULL,
        captured_at INTEGER NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (user_id, broker, local_date)
    );
    CREATE TABLE IF NOT EXISTS investigations (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS investigations_by_user ON investigations(user_id, created_at DESC);
    -- One sealed row per chat answer (agent_runs.py): its events, task contract and verdict.
    CREATE TABLE IF NOT EXISTS agent_runs (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        chat_id TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS agent_runs_by_user ON agent_runs(user_id, created_at DESC);
    CREATE TABLE IF NOT EXISTS financial_goals (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (user_id, id)
    );
    CREATE TABLE IF NOT EXISTS goal_allocations (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        updated_at INTEGER NOT NULL,
        data TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS financial_decisions (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (user_id, id)
    );
    -- Today's mutual fund NAVs from AMFI's public NAVAll.txt (app.amfi): public data, nothing personal.
    CREATE TABLE IF NOT EXISTS amfi_navs (
        isin TEXT PRIMARY KEY,
        scheme_code TEXT NOT NULL,
        scheme_name TEXT NOT NULL,
        amfi_category TEXT,
        nav TEXT NOT NULL,
        nav_date TEXT NOT NULL
    );
    -- NAV history of the benchmark index funds (app.benchmarks): public data, nothing personal.
    CREATE TABLE IF NOT EXISTS benchmark_navs (
        benchmark_id TEXT NOT NULL,
        nav_date TEXT NOT NULL,
        nav TEXT NOT NULL,
        PRIMARY KEY (benchmark_id, nav_date)
    );
    -- Anonymous daily counts per app page: no profile, session, IP or browser details.
    CREATE TABLE IF NOT EXISTS page_views (
        day TEXT NOT NULL,
        route TEXT NOT NULL,
        views INTEGER NOT NULL,
        PRIMARY KEY (day, route)
    );
    -- One anonymous row per chat answer for the admin page (answer_metrics.py): day, outcome, provider, duration and
    -- token counts only. No profile, chat, question, answer or time of day; a random id, so the order rows were
    -- added in cannot be matched against other tables.
    CREATE TABLE IF NOT EXISTS answer_metrics (
        id TEXT PRIMARY KEY,
        day TEXT NOT NULL,
        agent_type TEXT NOT NULL,
        status TEXT NOT NULL,
        error_code TEXT,
        provider TEXT,
        failed_over INTEGER NOT NULL DEFAULT 0,
        duration_ms INTEGER,
        model_calls INTEGER,
        prompt_tokens INTEGER,
        completion_tokens INTEGER
    ) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS answer_metrics_by_day ON answer_metrics(day);
    -- Company and fund-house logos, shared by every profile (logos.py): a key and a fetch
    -- outcome only, no profile data.
    CREATE TABLE IF NOT EXISTS logos (
        key TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        file TEXT,
        checked_at INTEGER NOT NULL
    );
    -- Questions asked per profile per local day, only when DAILY_QUESTION_LIMIT is set (limits.py).
    CREATE TABLE IF NOT EXISTS question_counts (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        day TEXT NOT NULL,
        questions INTEGER NOT NULL,
        PRIMARY KEY (user_id, day)
    );
    -- Questions counted in question_counts whose answer is still being worked on (limits.py). A request killed
    -- by a restart never confirms or releases its row; release_stale_reservations() gives the slot back.
    CREATE TABLE IF NOT EXISTS question_reservations (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        day TEXT NOT NULL,
        reserved_at INTEGER NOT NULL
    );
    -- Sign-in accounts (accounts.py): one Google account per profile, one profile per account.
    CREATE TABLE IF NOT EXISTS accounts (
        provider TEXT NOT NULL,
        subject TEXT NOT NULL,
        user_id TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
        email TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        last_sign_in_at INTEGER NOT NULL,
        PRIMARY KEY (provider, subject)
    );
""".format(users_columns=_USERS_COLUMNS)

# Columns added to ``users`` after its first release; CREATE TABLE IF NOT EXISTS
# leaves existing tables alone, so these are added in place.
_ADDED_USER_COLUMNS = {
    "storage_mode": "TEXT NOT NULL DEFAULT 'device'",
    "snapshot_retention_days": "INTEGER NOT NULL DEFAULT 365",
    "history_public_key": "TEXT",
    "history_key_pin": "TEXT",
    "history_key_recovery": "TEXT",
    "plan": "TEXT NOT NULL DEFAULT 'free'",
    # Monthly credits for paid plans that have them (credits.py).
    "plan_started_at": "TEXT",
    "credit_period_start": "TEXT",
    "credits_used": "INTEGER NOT NULL DEFAULT 0",
    "topup_credits": "INTEGER NOT NULL DEFAULT 0",
    # Random per-profile salt for mutual fund folio keys (mf_ledger.py), sealed with the profile's key.
    "folio_salt": "TEXT",
}


@contextmanager
def connect_db() -> Iterator[sqlite3.Connection]:
    """Yield a connection that commits on success, rolls back on error, and always closes."""
    DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection
    finally:
        connection.close()


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}


def _migrate_legacy_tables(connection: sqlite3.Connection) -> None:
    """Move pre-profile data aside so profiles can adopt it on first sign-in.

    Before profiles existed, chats were keyed by browser session. That table is
    renamed ``chats_legacy``; ``users.adopt_session_data`` moves a session's rows
    into the signed-in profile.
    """
    tables = {row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "chats" in tables and "session_id" in _columns(connection, "chats"):
        if "agent_type" not in _columns(connection, "chats"):
            connection.execute("ALTER TABLE chats ADD COLUMN agent_type TEXT NOT NULL DEFAULT 'portfolio'")
        connection.execute("ALTER TABLE chats RENAME TO chats_legacy")
        connection.execute("DROP INDEX IF EXISTS chats_by_session_update")
    if "oauth_sessions" in tables and "user_id" not in _columns(connection, "oauth_sessions"):
        connection.execute("ALTER TABLE oauth_sessions ADD COLUMN user_id TEXT REFERENCES users(id) ON DELETE SET NULL")


def _add_user_columns(connection: sqlite3.Connection) -> None:
    existing = _columns(connection, "users")
    for name, definition in _ADDED_USER_COLUMNS.items():
        if name not in existing:
            connection.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")


def _drop_unique_display_name(connection: sqlite3.Connection) -> None:
    """Rebuild ``users`` without the UNIQUE constraint on ``display_name`` (SQLite cannot drop one in place).

    Names were unique so the shared-computer picker could tell profiles apart. With account sign-in two
    strangers may choose the same name, and refusing the second would tell them the first exists; local mode
    still refuses duplicates in ``users.create_user``. Follows SQLite's documented rebuild: foreign keys off
    (so dropping the old table cascades nothing), copy, drop, rename, in one transaction.
    """
    if not any(row["unique"] and row["origin"] == "u" for row in connection.execute("PRAGMA index_list(users)")):
        return
    connection.commit()
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        if connection.execute("PRAGMA foreign_keys").fetchone()[0]:
            raise RuntimeError("Could not turn off foreign keys to rebuild the users table.")
        columns = ", ".join(row["name"] for row in connection.execute("PRAGMA table_info(users)"))
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(f"CREATE TABLE users_rebuilt {_USERS_COLUMNS}")
            connection.execute(f"INSERT INTO users_rebuilt ({columns}) SELECT {columns} FROM users")
            connection.execute("DROP TABLE users")
            connection.execute("ALTER TABLE users_rebuilt RENAME TO users")
        except BaseException:
            connection.rollback()
            raise
        connection.commit()
    finally:
        connection.execute("PRAGMA foreign_keys = ON")
    logger.info("users_table_rebuilt: profile names no longer need to be unique")


class SecondProcessError(RuntimeError):
    """Another app process already serves this data directory."""


_process_lock: object | None = None


def claim_single_process() -> None:
    """Refuse to serve the database from a second process (``uvicorn --workers 2``, two containers).

    Unlocked history keys, rate limits and private-mode chats live in this process's memory, so a second worker would silently split them. An exclusive ``flock`` on
    ``app.lock`` beside the database is held for the life of the process; the OS releases it on exit,
    however the process ends. Held once per process (the test suite starts the app many times).
    """
    global _process_lock
    if _process_lock is not None:
        return
    try:
        import fcntl
    except ImportError:  # Windows: no flock; CA Mode is run in Docker or on macOS/Linux.
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = open(DATA_DIR / "app.lock", "a+")  # noqa: SIM115 - held until the process exits
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise SecondProcessError(
            f"Another CA Mode process is already using {DATA_DIR}. Run one worker only (uvicorn --workers 1)."
        ) from exc
    except OSError:
        # A file system without flock support: carry on, as before this check existed.
        logger.warning("single_process_lock_unavailable", extra={"path": str(DATA_DIR / "app.lock")})
        handle.close()
        return
    _process_lock = handle


def initialize_db() -> None:
    with connect_db() as connection:
        # WAL is persistent in the database file, so it only needs setting once.
        connection.execute("PRAGMA journal_mode = WAL")
        _migrate_legacy_tables(connection)
        connection.executescript(_SCHEMA)
        _add_user_columns(connection)
        _drop_unique_display_name(connection)
    try:
        os.chmod(DATABASE_PATH, 0o600)
    except OSError:
        logger.warning("Could not restrict local database file permissions")
