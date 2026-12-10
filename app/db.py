import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .config import settings


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.database_path, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    Path(settings.database_path).parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS search_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                query TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_search_log_created ON search_log(created_at);
            CREATE INDEX IF NOT EXISTS idx_search_log_user ON search_log(user_id, created_at);

            CREATE TABLE IF NOT EXISTS user_interest_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                query TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_user_interest_user_time ON user_interest_log(user_id, created_at);
            CREATE TABLE IF NOT EXISTS app_migrations (
                version TEXT PRIMARY KEY,
                applied_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS video_cache (
                cache_key TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS favorites (
                user_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                item_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY(user_id, video_id)
            );
            CREATE TABLE IF NOT EXISTS history (
                user_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                item_json TEXT NOT NULL,
                watched_at REAL NOT NULL,
                PRIMARY KEY(user_id, video_id)
            );
            CREATE TABLE IF NOT EXISTS watch_later (
                user_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                item_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY(user_id, video_id)
            );
            CREATE TABLE IF NOT EXISTS notes (
                user_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                note TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY(user_id, video_id)
            );

            CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                username_norm TEXT NOT NULL UNIQUE,
                password_hash TEXT,
                email TEXT,
                display_name TEXT,
                avatar_url TEXT,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS account_sessions (
                token_hash TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                expires_at REAL NOT NULL,
                created_at REAL NOT NULL,
                FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_account_sessions_expiry ON account_sessions(expires_at);
            CREATE TABLE IF NOT EXISTS oauth_accounts (
                provider TEXT NOT NULL,
                subject TEXT NOT NULL,
                account_id TEXT NOT NULL,
                email TEXT,
                display_name TEXT,
                access_token_enc TEXT,
                refresh_token_enc TEXT,
                token_expires_at REAL,
                updated_at REAL NOT NULL,
                PRIMARY KEY(provider, subject),
                FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_oauth_account ON oauth_accounts(account_id, provider);
            CREATE TABLE IF NOT EXISTS oauth_handoff (
                state TEXT PRIMARY KEY,
                source_user_id TEXT NOT NULL,
                account_id TEXT,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS oauth_states (
                state TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                nonce TEXT NOT NULL,
                account_id TEXT,
                source_user_id TEXT,
                created_at REAL NOT NULL
            );
            """
        )
        # Safe migration for databases created by an older VideoHub version.
        account_columns = {row[1] for row in conn.execute("PRAGMA table_info(accounts)").fetchall()}
        if "avatar_url" not in account_columns:
            conn.execute("ALTER TABLE accounts ADD COLUMN avatar_url TEXT")
        # Backfill old searches into the separate interest history once. Quota accounting
        # continues to use search_log only, while cached searches can also be remembered.
        migrated = conn.execute("SELECT 1 FROM app_migrations WHERE version='user_interest_log_v1'").fetchone()
        if not migrated:
            conn.execute("""INSERT INTO user_interest_log(user_id,query,created_at)
                           SELECT user_id,query,created_at FROM search_log""")
            conn.execute("INSERT INTO app_migrations(version,applied_at) VALUES('user_interest_log_v1',?)", (time.time(),))


def get_cache(cache_key: str) -> dict[str, Any] | None:
    now = time.time()
    with connect() as conn:
        row = conn.execute(
            "SELECT payload FROM video_cache WHERE cache_key=? AND expires_at>?",
            (cache_key, now),
        ).fetchone()
        if row:
            try:
                return json.loads(row["payload"])
            except json.JSONDecodeError:
                return None
        conn.execute("DELETE FROM video_cache WHERE expires_at<=?", (now,))
    return None


def set_cache(cache_key: str, payload: dict[str, Any], ttl: int) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO video_cache(cache_key,payload,expires_at) VALUES(?,?,?)",
            (cache_key, json.dumps(payload, ensure_ascii=False), time.time() + ttl),
        )


def reserve_search(user_id: str, query: str, limit: int) -> int:
    """Record a real API request, enforcing a conservative rolling 24h cap."""
    now = time.time()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        last_user = conn.execute(
            "SELECT created_at FROM search_log WHERE user_id=? ORDER BY created_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if last_user and now - float(last_user["created_at"]) < 2:
            raise ValueError("Подожди пару секунд перед следующим поиском.")
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM search_log WHERE created_at>?",
            (now - 86400,),
        ).fetchone()["n"]
        if int(total) >= limit:
            raise RuntimeError("Достигнут дневной лимит поиска приложения. Попробуй позже.")
        conn.execute(
            "INSERT INTO search_log(user_id,query,created_at) VALUES(?,?,?)",
            (user_id, query, now),
        )
        return max(0, limit - int(total) - 1)


def save_history(user_id: str, item: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO history(user_id,video_id,item_json,watched_at) VALUES(?,?,?,?)",
            (user_id, item["videoId"], json.dumps(item, ensure_ascii=False), time.time()),
        )


def list_history(user_id: str, limit: int = 30) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT item_json FROM history WHERE user_id=? ORDER BY watched_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [json.loads(row["item_json"]) for row in rows]


def add_favorite(user_id: str, item: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO favorites(user_id,video_id,item_json,created_at) VALUES(?,?,?,?)",
            (user_id, item["videoId"], json.dumps(item, ensure_ascii=False), time.time()),
        )


def remove_favorite(user_id: str, video_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "DELETE FROM favorites WHERE user_id=? AND video_id=?",
            (user_id, video_id),
        )


def list_favorites(user_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT item_json FROM favorites WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [json.loads(row["item_json"]) for row in rows]


def add_watch_later(user_id: str, item: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO watch_later(user_id,video_id,item_json,created_at) VALUES(?,?,?,?)",
            (user_id, item["videoId"], json.dumps(item, ensure_ascii=False), time.time()),
        )


def remove_watch_later(user_id: str, video_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM watch_later WHERE user_id=? AND video_id=?", (user_id, video_id))


def list_watch_later(user_id: str, limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT item_json FROM watch_later WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [json.loads(row["item_json"]) for row in rows]


def get_note(user_id: str, video_id: str) -> str:
    with connect() as conn:
        row = conn.execute(
            "SELECT note FROM notes WHERE user_id=? AND video_id=?",
            (user_id, video_id),
        ).fetchone()
    return str(row["note"]) if row else ""


def save_note(user_id: str, video_id: str, note: str) -> None:
    with connect() as conn:
        if not note.strip():
            conn.execute("DELETE FROM notes WHERE user_id=? AND video_id=?", (user_id, video_id))
        else:
            conn.execute(
                "INSERT OR REPLACE INTO notes(user_id,video_id,note,updated_at) VALUES(?,?,?,?)",
                (user_id, video_id, note.strip(), time.time()),
            )


# ------------------------- Account and OAuth storage -------------------------

def create_account(account_id: str, username: str, username_norm: str, password_hash: str | None = None,
                   email: str | None = None, display_name: str | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO accounts(id,username,username_norm,password_hash,email,display_name,created_at) VALUES(?,?,?,?,?,?,?)",
            (account_id, username, username_norm, password_hash, email, display_name, time.time()),
        )


def get_account_by_username(username_norm: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE username_norm=?", (username_norm,)).fetchone()
    return dict(row) if row else None


def get_account(account_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT id,username,email,display_name,avatar_url,created_at FROM accounts WHERE id=?", (account_id,)).fetchone()
    return dict(row) if row else None


def update_account_profile(account_id: str, email: str | None, display_name: str | None,
                           avatar_url: str | None = None) -> None:
    with connect() as conn:
        conn.execute("""UPDATE accounts SET email=COALESCE(?,email), display_name=COALESCE(?,display_name),
                       avatar_url=COALESCE(?,avatar_url) WHERE id=?""",
                     (email, display_name, avatar_url, account_id))


def record_search_interest(user_id: str, query: str) -> None:
    clean_query = " ".join(str(query).split()).strip()[:100]
    if not clean_query:
        return
    with connect() as conn:
        conn.execute("INSERT INTO user_interest_log(user_id,query,created_at) VALUES(?,?,?)",
                     (user_id, clean_query, time.time()))


def list_search_interests(user_id: str, limit: int = 5) -> list[str]:
    """Return recent, frequently used search phrases as personal interests."""
    with connect() as conn:
        rows = conn.execute("""SELECT query, COUNT(*) AS uses, MAX(created_at) AS last_used
                               FROM user_interest_log WHERE user_id=? AND created_at>?
                               GROUP BY lower(query) ORDER BY uses DESC, last_used DESC LIMIT ?""",
                            (user_id, time.time() - 90 * 86400, max(1, min(limit, 10)))).fetchall()
    return [str(row["query"]) for row in rows if str(row["query"]).strip()]


def create_session(token_hash: str, account_id: str, expires_at: float) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM account_sessions WHERE expires_at<=?", (time.time(),))
        conn.execute("INSERT OR REPLACE INTO account_sessions(token_hash,account_id,expires_at,created_at) VALUES(?,?,?,?)",
                     (token_hash, account_id, expires_at, time.time()))


def get_session_account(token_hash: str) -> str | None:
    now = time.time()
    with connect() as conn:
        row = conn.execute("SELECT account_id FROM account_sessions WHERE token_hash=? AND expires_at>?", (token_hash, now)).fetchone()
        if row:
            return str(row["account_id"])
        conn.execute("DELETE FROM account_sessions WHERE token_hash=? OR expires_at<=?", (token_hash, now))
    return None


def delete_session(token_hash: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM account_sessions WHERE token_hash=?", (token_hash,))


def save_oauth_state(state: str, provider: str, nonce: str, account_id: str | None, source_user_id: str | None) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM oauth_states WHERE created_at<?", (time.time() - 900,))
        conn.execute("INSERT INTO oauth_states(state,provider,nonce,account_id,source_user_id,created_at) VALUES(?,?,?,?,?,?)",
                     (state, provider, nonce, account_id, source_user_id, time.time()))


def consume_oauth_state(state: str, provider: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM oauth_states WHERE state=? AND provider=? AND created_at>?",
                           (state, provider, time.time() - 900)).fetchone()
        conn.execute("DELETE FROM oauth_states WHERE state=?", (state,))
    return dict(row) if row else None


def get_oauth_account(provider: str, subject: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM oauth_accounts WHERE provider=? AND subject=?", (provider, subject)).fetchone()
    return dict(row) if row else None


def get_account_oauth(account_id: str, provider: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM oauth_accounts WHERE account_id=? AND provider=?", (account_id, provider)).fetchone()
    return dict(row) if row else None


def save_oauth_account(provider: str, subject: str, account_id: str, email: str | None,
                       display_name: str | None, access_token_enc: str | None = None,
                       refresh_token_enc: str | None = None, token_expires_at: float | None = None) -> None:
    with connect() as conn:
        old = conn.execute("SELECT access_token_enc,refresh_token_enc FROM oauth_accounts WHERE provider=? AND subject=?",
                           (provider, subject)).fetchone()
        if old:
            access_token_enc = access_token_enc or old["access_token_enc"]
            refresh_token_enc = refresh_token_enc or old["refresh_token_enc"]
        conn.execute("""INSERT INTO oauth_accounts(provider,subject,account_id,email,display_name,access_token_enc,
                       refresh_token_enc,token_expires_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(provider,subject) DO UPDATE SET account_id=excluded.account_id,email=excluded.email,
                       display_name=excluded.display_name,access_token_enc=excluded.access_token_enc,
                       refresh_token_enc=excluded.refresh_token_enc,token_expires_at=excluded.token_expires_at,
                       updated_at=excluded.updated_at""",
                     (provider, subject, account_id, email, display_name, access_token_enc,
                      refresh_token_enc, token_expires_at, time.time()))


def update_oauth_tokens(provider: str, subject: str, access_token_enc: str, refresh_token_enc: str | None,
                        token_expires_at: float) -> None:
    with connect() as conn:
        conn.execute("""UPDATE oauth_accounts SET access_token_enc=?,
                       refresh_token_enc=COALESCE(?,refresh_token_enc),token_expires_at=?,updated_at=?
                       WHERE provider=? AND subject=?""",
                     (access_token_enc, refresh_token_enc, token_expires_at, time.time(), provider, subject))


def list_account_connections(account_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT provider,email,display_name,updated_at FROM oauth_accounts WHERE account_id=?",
                            (account_id,)).fetchall()
    return [dict(row) for row in rows]


def merge_user_data(source_user_id: str | None, target_user_id: str) -> None:
    """Move anonymous Telegram data into an account after sign-up; retain the newest history."""
    if not source_user_id or source_user_id == target_user_id:
        return
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""INSERT OR IGNORE INTO favorites(user_id,video_id,item_json,created_at)
                       SELECT ?,video_id,item_json,created_at FROM favorites WHERE user_id=?""",
                     (target_user_id, source_user_id))
        conn.execute("""INSERT OR REPLACE INTO history(user_id,video_id,item_json,watched_at)
                       SELECT ?,video_id,item_json,watched_at FROM history WHERE user_id=?""",
                     (target_user_id, source_user_id))
        conn.execute("""INSERT OR IGNORE INTO notes(user_id,video_id,note,updated_at)
                       SELECT ?,video_id,note,updated_at FROM notes WHERE user_id=?""",
                     (target_user_id, source_user_id))
        conn.execute("UPDATE search_log SET user_id=? WHERE user_id=?", (target_user_id, source_user_id))
        conn.execute("UPDATE user_interest_log SET user_id=? WHERE user_id=?", (target_user_id, source_user_id))
        conn.execute("DELETE FROM favorites WHERE user_id=?", (source_user_id,))
        conn.execute("DELETE FROM history WHERE user_id=?", (source_user_id,))
        conn.execute("DELETE FROM notes WHERE user_id=?", (source_user_id,))
        conn.execute("""INSERT OR IGNORE INTO watch_later(user_id,video_id,item_json,created_at)
                       SELECT ?,video_id,item_json,created_at FROM watch_later WHERE user_id=?""",
                     (target_user_id, source_user_id))
        conn.execute("DELETE FROM watch_later WHERE user_id=?", (source_user_id,))


# ---- OAuth hand-off: sign in in the external browser, finish inside Telegram ----

def create_handoff(state: str, source_user_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM oauth_handoff WHERE created_at<?", (time.time() - 900,))
        conn.execute("INSERT OR REPLACE INTO oauth_handoff(state,source_user_id,account_id,created_at) VALUES(?,?,NULL,?)",
                     (state, source_user_id, time.time()))


def complete_handoff(state: str, account_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute("UPDATE oauth_handoff SET account_id=? WHERE state=? AND created_at>?",
                           (account_id, state, time.time() - 900))
        return cur.rowcount > 0


def take_handoff(state: str, source_user_id: str) -> tuple[bool, str | None]:
    """Returns (exists, account_id). Consumes the row once completed."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM oauth_handoff WHERE state=? AND source_user_id=? AND created_at>?",
                           (state, source_user_id, time.time() - 900)).fetchone()
        if not row:
            return False, None
        if row["account_id"]:
            conn.execute("DELETE FROM oauth_handoff WHERE state=?", (state,))
            return True, str(row["account_id"])
        return True, None
