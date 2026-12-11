import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .config import settings


@contextmanager
def connect():
    """Open a connection, commit on success, and always close it.

    The old version relied on ``with sqlite3.connect()`` which only commits and
    leaves the file handle open, slowly leaking connections on a long-running
    server (and causing "database is locked" under load on Render).
    """
    conn = sqlite3.connect(settings.database_path, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=15000")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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
            CREATE TABLE IF NOT EXISTS youtube_api_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                method TEXT NOT NULL,
                bucket TEXT NOT NULL,
                quota_cost INTEGER NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_youtube_usage_user_time
                ON youtube_api_usage(user_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_youtube_usage_bucket_time
                ON youtube_api_usage(bucket, created_at);
            CREATE TABLE IF NOT EXISTS recommendation_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                item_json TEXT NOT NULL,
                watch_seconds REAL NOT NULL DEFAULT 0,
                duration_seconds REAL NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_reco_events_user_time
                ON recommendation_events(user_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_reco_events_user_video
                ON recommendation_events(user_id, video_id, created_at);
            CREATE TABLE IF NOT EXISTS recommendation_cursors (
                user_id TEXT NOT NULL,
                topic_key TEXT NOT NULL,
                next_page_token TEXT,
                updated_at REAL NOT NULL,
                PRIMARY KEY(user_id, topic_key)
            );
            CREATE TABLE IF NOT EXISTS video_reactions (
                user_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                rating TEXT NOT NULL CHECK(rating IN ('like','dislike')),
                item_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY(user_id, video_id)
            );
            CREATE INDEX IF NOT EXISTS idx_video_reactions_video_rating
                ON video_reactions(video_id, rating);
            CREATE TABLE IF NOT EXISTS youtube_subscriptions (
                user_id TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                subscription_id TEXT,
                title TEXT NOT NULL DEFAULT '',
                thumbnail TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL,
                PRIMARY KEY(user_id, channel_id)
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
                scopes TEXT NOT NULL DEFAULT '',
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
        oauth_columns = {row[1] for row in conn.execute("PRAGMA table_info(oauth_accounts)").fetchall()}
        if "scopes" not in oauth_columns:
            conn.execute("ALTER TABLE oauth_accounts ADD COLUMN scopes TEXT NOT NULL DEFAULT ''")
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


def invalidate_cache_prefix(prefix: str) -> None:
    """Remove cached variants sharing a key prefix after a user changes YouTube state."""
    if not prefix:
        return
    with connect() as conn:
        conn.execute(
            "DELETE FROM video_cache WHERE substr(cache_key,1,?)=?",
            (len(prefix), prefix),
        )


def _youtube_day_start() -> float:
    """YouTube daily quota resets at midnight Pacific Time."""
    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def reserve_youtube_api_call(
    user_id: str,
    method: str,
    quota_cost: int = 1,
    *,
    user_limit: int | None = None,
    shared_units_limit: int | None = None,
) -> int:
    """Atomically reserve one non-search YouTube API call and its project units."""
    user_limit = user_limit or settings.youtube_requests_per_user
    shared_units_limit = shared_units_limit or settings.youtube_daily_shared_units
    now = time.time()
    day_start = _youtube_day_start()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        user_calls = int(conn.execute(
            "SELECT COUNT(*) FROM youtube_api_usage WHERE user_id=? AND created_at>=?",
            (user_id, day_start),
        ).fetchone()[0])
        if user_calls >= user_limit:
            raise RuntimeError(f"Достигнут личный лимит YouTube API: {user_limit} запросов за сутки.")
        shared_used = int(conn.execute(
            "SELECT COALESCE(SUM(quota_cost),0) FROM youtube_api_usage WHERE bucket='shared' AND created_at>=?",
            (day_start,),
        ).fetchone()[0])
        if shared_used + quota_cost > shared_units_limit:
            raise RuntimeError("Исчерпана общая дневная квота YouTube API проекта. Она общая для всех пользователей.")
        conn.execute(
            "INSERT INTO youtube_api_usage(user_id,method,bucket,quota_cost,created_at) VALUES(?,?,?,?,?)",
            (user_id, method, "shared", quota_cost, now),
        )
        return max(0, user_limit - user_calls - 1)


def reserve_search(
    user_id: str,
    query: str,
    user_search_limit: int,
    project_search_limit: int | None = None,
    user_request_limit: int | None = None,
) -> dict[str, int]:
    """Reserve search.list against both per-user and Google-project daily buckets."""
    project_search_limit = project_search_limit or settings.youtube_project_search_limit
    user_request_limit = user_request_limit or settings.youtube_requests_per_user
    now = time.time()
    day_start = _youtube_day_start()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        last_user = conn.execute(
            "SELECT created_at FROM search_log WHERE user_id=? ORDER BY created_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        if last_user and now - float(last_user["created_at"]) < 2:
            raise ValueError("Подожди пару секунд перед следующим поиском.")
        user_searches = int(conn.execute(
            "SELECT COUNT(*) FROM search_log WHERE user_id=? AND created_at>=?",
            (user_id, day_start),
        ).fetchone()[0])
        if user_searches >= user_search_limit:
            raise RuntimeError(f"Ты достиг личного лимита поиска: {user_search_limit} запросов в сутки.")
        project_searches = int(conn.execute(
            "SELECT COUNT(*) FROM youtube_api_usage WHERE bucket='search' AND created_at>=?",
            (day_start,),
        ).fetchone()[0])
        if project_searches >= project_search_limit:
            raise RuntimeError(
                "Исчерпана общая квота поиска YouTube: лимит проекта действует на всех пользователей. "
                "Для увеличения Google должен одобрить дополнительную квоту."
            )
        user_calls = int(conn.execute(
            "SELECT COUNT(*) FROM youtube_api_usage WHERE user_id=? AND created_at>=?",
            (user_id, day_start),
        ).fetchone()[0])
        if user_calls >= user_request_limit:
            raise RuntimeError(f"Достигнут личный лимит YouTube API: {user_request_limit} запросов за сутки.")
        conn.execute(
            "INSERT INTO search_log(user_id,query,created_at) VALUES(?,?,?)",
            (user_id, query, now),
        )
        conn.execute(
            "INSERT INTO youtube_api_usage(user_id,method,bucket,quota_cost,created_at) VALUES(?,?,?,?,?)",
            (user_id, "search.list", "search", 1, now),
        )
        return {
            "remainingUserSearches": max(0, user_search_limit - user_searches - 1),
            "remainingUserRequests": max(0, user_request_limit - user_calls - 1),
            "remainingProjectSearches": max(0, project_search_limit - project_searches - 1),
        }



def get_youtube_quota_status(
    user_id: str,
    *,
    user_search_limit: int | None = None,
    user_request_limit: int | None = None,
    project_search_limit: int | None = None,
    shared_units_limit: int | None = None,
) -> dict[str, int]:
    """Return application caps and shared YouTube project quota usage for today (Pacific time)."""
    user_search_limit = user_search_limit or settings.daily_search_limit
    user_request_limit = user_request_limit or settings.youtube_requests_per_user
    project_search_limit = project_search_limit or settings.youtube_project_search_limit
    shared_units_limit = shared_units_limit or settings.youtube_daily_shared_units
    day_start = _youtube_day_start()
    with connect() as conn:
        user_searches = int(conn.execute(
            "SELECT COUNT(*) FROM search_log WHERE user_id=? AND created_at>=?", (user_id, day_start)
        ).fetchone()[0])
        user_calls = int(conn.execute(
            "SELECT COUNT(*) FROM youtube_api_usage WHERE user_id=? AND created_at>=?", (user_id, day_start)
        ).fetchone()[0])
        project_searches = int(conn.execute(
            "SELECT COUNT(*) FROM youtube_api_usage WHERE bucket='search' AND created_at>=?", (day_start,)
        ).fetchone()[0])
        shared_used = int(conn.execute(
            "SELECT COALESCE(SUM(quota_cost),0) FROM youtube_api_usage WHERE bucket='shared' AND created_at>=?", (day_start,)
        ).fetchone()[0])
    return {
        "remainingUserSearches": max(0, user_search_limit - user_searches),
        "remainingUserRequests": max(0, user_request_limit - user_calls),
        "remainingProjectSearches": max(0, project_search_limit - project_searches),
        "remainingProjectSharedUnits": max(0, shared_units_limit - shared_used),
        "usedProjectSearches": project_searches,
        "usedProjectSharedUnits": shared_used,
    }

def save_recommendation_event(
    user_id: str,
    event_type: str,
    item: dict[str, Any],
    watch_seconds: float = 0,
    duration_seconds: float = 0,
) -> None:
    allowed = {"impression", "open", "watch_progress", "completed", "loop", "skipped", "liked", "disliked", "rating_removed", "not_interested", "channel_not_interested"}
    if event_type not in allowed or not item.get("videoId"):
        return
    now = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT INTO recommendation_events(user_id,video_id,event_type,item_json,watch_seconds,duration_seconds,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (user_id, str(item["videoId"]), event_type, json.dumps(item, ensure_ascii=False),
             max(0.0, min(float(watch_seconds or 0), 86400.0)),
             max(0.0, min(float(duration_seconds or 0), 86400.0)), now),
        )


def get_recommendation_signals(user_id: str) -> dict[str, Any]:
    since = time.time() - 180 * 86400
    with connect() as conn:
        searches = conn.execute(
            "SELECT query,COUNT(*) AS uses,MAX(created_at) AS last_used FROM user_interest_log "
            "WHERE user_id=? AND created_at>? GROUP BY lower(query) ORDER BY last_used DESC LIMIT 40",
            (user_id, since),
        ).fetchall()
        events = conn.execute(
            "SELECT video_id,event_type,item_json,watch_seconds,duration_seconds,created_at "
            "FROM recommendation_events WHERE user_id=? AND created_at>? ORDER BY created_at DESC LIMIT 5000",
            (user_id, since),
        ).fetchall()
        # Recent history from the legacy library is also useful as a weak signal.
        # Older history is deliberately not used to infer current interests.
        recent_history = conn.execute(
            "SELECT video_id,item_json,watched_at FROM history WHERE user_id=? AND watched_at>? "
            "ORDER BY watched_at DESC LIMIT 240",
            (user_id, time.time() - 120 * 86400),
        ).fetchall()
        favorites = conn.execute("SELECT item_json FROM favorites WHERE user_id=? ORDER BY created_at DESC LIMIT 300", (user_id,)).fetchall()
        later = conn.execute("SELECT item_json FROM watch_later WHERE user_id=? ORDER BY created_at DESC LIMIT 300", (user_id,)).fetchall()
        subscriptions = conn.execute(
            "SELECT channel_id,title,thumbnail,subscription_id FROM youtube_subscriptions WHERE user_id=?",
            (user_id,),
        ).fetchall()
        reactions = conn.execute(
            "SELECT video_id,rating,item_json,created_at FROM video_reactions WHERE user_id=? ORDER BY created_at DESC LIMIT 400",
            (user_id,),
        ).fetchall()
    return {
        "reactions": [dict(row) for row in reactions],
        "searches": [dict(row) for row in searches],
        "events": [dict(row) for row in events],
        "history": [dict(row) for row in recent_history],
        "favorites": [json.loads(row["item_json"]) for row in favorites],
        "watchLater": [json.loads(row["item_json"]) for row in later],
        "subscriptions": [dict(row) for row in subscriptions],
    }


def get_history_video_ids(user_id: str, limit: int = 20000) -> set[str]:
    """Return previously watched IDs so the homepage never recommends them again."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT video_id FROM history WHERE user_id=? ORDER BY watched_at DESC LIMIT ?",
            (user_id, max(1, min(int(limit), 50000))),
        ).fetchall()
    return {str(row["video_id"]) for row in rows if row["video_id"]}


def set_video_reaction(user_id: str, video_id: str, rating: str, item: dict[str, Any]) -> None:
    """Persist a VideoHub-local reaction; it is separate from public YouTube like counts."""
    if rating not in {"like", "dislike", "none"}:
        raise ValueError("unsupported reaction")
    with connect() as conn:
        if rating == "none":
            conn.execute("DELETE FROM video_reactions WHERE user_id=? AND video_id=?", (user_id, video_id))
        else:
            conn.execute(
                "INSERT INTO video_reactions(user_id,video_id,rating,item_json,created_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(user_id,video_id) DO UPDATE SET rating=excluded.rating,item_json=excluded.item_json,created_at=excluded.created_at",
                (user_id, video_id, rating, json.dumps(item, ensure_ascii=False), time.time()),
            )


def list_video_reactions(user_id: str, rating: str = "like", limit: int = 100) -> list[dict[str, Any]]:
    if rating not in {"like", "dislike"}:
        return []
    with connect() as conn:
        rows = conn.execute(
            "SELECT item_json FROM video_reactions WHERE user_id=? AND rating=? ORDER BY created_at DESC LIMIT ?",
            (user_id, rating, max(1, min(int(limit), 500))),
        ).fetchall()
    result = []
    for row in rows:
        try:
            item = json.loads(row["item_json"])
            if isinstance(item, dict):
                result.append(item)
        except (TypeError, json.JSONDecodeError):
            continue
    return result


def get_video_reaction_summary(user_id: str, video_ids: list[str]) -> dict[str, dict[str, Any]]:
    ids = list(dict.fromkeys(str(v) for v in video_ids if v))[:50]
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT video_id, SUM(CASE WHEN rating='like' THEN 1 ELSE 0 END) AS likes, "
            f"SUM(CASE WHEN rating='dislike' THEN 1 ELSE 0 END) AS dislikes, "
            f"MAX(CASE WHEN user_id=? THEN rating ELSE NULL END) AS my_rating "
            f"FROM video_reactions WHERE video_id IN ({marks}) GROUP BY video_id",
            [user_id, *ids],
        ).fetchall()
    result = {video_id: {"likes": 0, "dislikes": 0, "rating": "none"} for video_id in ids}
    for row in rows:
        result[str(row["video_id"])] = {
            "likes": int(row["likes"] or 0),
            "dislikes": int(row["dislikes"] or 0),
            "rating": str(row["my_rating"] or "none"),
        }
    return result


def get_recommendation_cursor(user_id: str, topic_key: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT next_page_token FROM recommendation_cursors WHERE user_id=? AND topic_key=?",
            (user_id, topic_key),
        ).fetchone()
    return str(row["next_page_token"]) if row and row["next_page_token"] else None


def set_recommendation_cursor(user_id: str, topic_key: str, next_page_token: str | None) -> None:
    with connect() as conn:
        if not next_page_token:
            conn.execute(
                "DELETE FROM recommendation_cursors WHERE user_id=? AND topic_key=?",
                (user_id, topic_key),
            )
            return
        conn.execute(
            "INSERT INTO recommendation_cursors(user_id,topic_key,next_page_token,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id,topic_key) DO UPDATE SET "
            "next_page_token=excluded.next_page_token,updated_at=excluded.updated_at",
            (user_id, topic_key, str(next_page_token)[:1000], time.time()),
        )


def get_recently_exposed_video_ids(user_id: str, days: int = 4, limit: int = 400) -> set[str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT video_id FROM recommendation_events WHERE user_id=? AND event_type='impression' "
            "AND created_at>? ORDER BY created_at DESC LIMIT ?",
            (user_id, time.time() - days * 86400, limit),
        ).fetchall()
    return {str(row["video_id"]) for row in rows}


def upsert_youtube_subscriptions(user_id: str, items: list[dict[str, Any]]) -> None:
    now = time.time()
    with connect() as conn:
        conn.executemany(
            "INSERT INTO youtube_subscriptions(user_id,channel_id,subscription_id,title,thumbnail,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,channel_id) DO UPDATE SET "
            "subscription_id=excluded.subscription_id,title=excluded.title,thumbnail=excluded.thumbnail,updated_at=excluded.updated_at",
            [(user_id, str(item.get("channelId", "")), item.get("subscriptionId"),
              str(item.get("title", "Канал"))[:200], str(item.get("thumbnail", ""))[:1000], now)
             for item in items if item.get("channelId")],
        )


def get_youtube_subscription(user_id: str, channel_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM youtube_subscriptions WHERE user_id=? AND channel_id=?",
            (user_id, channel_id),
        ).fetchone()
    return dict(row) if row else None


def remove_youtube_subscription(user_id: str, channel_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM youtube_subscriptions WHERE user_id=? AND channel_id=?", (user_id, channel_id))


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


def renew_session(token_hash: str, expires_at: float, renew_within_seconds: int = 7 * 86400) -> bool:
    """Sliding renewal for a valid persistent login cookie; never creates a new session."""
    now = time.time()
    with connect() as conn:
        row = conn.execute(
            "SELECT expires_at FROM account_sessions WHERE token_hash=? AND expires_at>?",
            (token_hash, now),
        ).fetchone()
        if not row or float(row["expires_at"]) > now + renew_within_seconds:
            return False
        conn.execute("UPDATE account_sessions SET expires_at=? WHERE token_hash=?", (expires_at, token_hash))
        return True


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
                       refresh_token_enc: str | None = None, token_expires_at: float | None = None,
                       scopes: str | None = None) -> None:
    with connect() as conn:
        old = conn.execute("SELECT access_token_enc,refresh_token_enc,scopes FROM oauth_accounts WHERE provider=? AND subject=?",
                           (provider, subject)).fetchone()
        if old:
            access_token_enc = access_token_enc or old["access_token_enc"]
            refresh_token_enc = refresh_token_enc or old["refresh_token_enc"]
            scopes = scopes or old["scopes"]
        conn.execute("""INSERT INTO oauth_accounts(provider,subject,account_id,email,display_name,access_token_enc,
                       refresh_token_enc,token_expires_at,scopes,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(provider,subject) DO UPDATE SET account_id=excluded.account_id,email=excluded.email,
                       display_name=excluded.display_name,access_token_enc=excluded.access_token_enc,
                       refresh_token_enc=excluded.refresh_token_enc,token_expires_at=excluded.token_expires_at,
                       scopes=excluded.scopes,
                       updated_at=excluded.updated_at""",
                     (provider, subject, account_id, email, display_name, access_token_enc,
                      refresh_token_enc, token_expires_at, scopes or "", time.time()))


def update_oauth_tokens(provider: str, subject: str, access_token_enc: str, refresh_token_enc: str | None,
                        token_expires_at: float) -> None:
    with connect() as conn:
        conn.execute("""UPDATE oauth_accounts SET access_token_enc=?,
                       refresh_token_enc=COALESCE(?,refresh_token_enc),token_expires_at=?,updated_at=?
                       WHERE provider=? AND subject=?""",
                     (access_token_enc, refresh_token_enc, token_expires_at, time.time(), provider, subject))


def list_account_connections(account_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT provider,email,display_name,updated_at,scopes FROM oauth_accounts WHERE account_id=?",
                            (account_id,)).fetchall()
    result = []
    write_scope = "https://www.googleapis.com/auth/youtube.force-ssl"
    for row in rows:
        item = dict(row)
        scopes = set(str(item.pop("scopes", "")).split())
        item["youtube_write_enabled"] = bool(scopes.intersection({
            write_scope, "https://www.googleapis.com/auth/youtube",
        })) if item["provider"] == "google" else False
        result.append(item)
    return result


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
        conn.execute("UPDATE youtube_api_usage SET user_id=? WHERE user_id=?", (target_user_id, source_user_id))
        conn.execute("""INSERT OR REPLACE INTO recommendation_cursors(user_id,topic_key,next_page_token,updated_at)
                       SELECT ?,topic_key,next_page_token,updated_at FROM recommendation_cursors WHERE user_id=?""",
                     (target_user_id, source_user_id))
        conn.execute("""INSERT INTO recommendation_events(user_id,video_id,event_type,item_json,watch_seconds,duration_seconds,created_at)
                       SELECT ?,video_id,event_type,item_json,watch_seconds,duration_seconds,created_at
                       FROM recommendation_events WHERE user_id=?""", (target_user_id, source_user_id))
        conn.execute("""INSERT OR IGNORE INTO youtube_subscriptions(user_id,channel_id,subscription_id,title,thumbnail,updated_at)
                       SELECT ?,channel_id,subscription_id,title,thumbnail,updated_at FROM youtube_subscriptions WHERE user_id=?""",
                     (target_user_id, source_user_id))
        conn.execute("DELETE FROM favorites WHERE user_id=?", (source_user_id,))
        conn.execute("DELETE FROM history WHERE user_id=?", (source_user_id,))
        conn.execute("DELETE FROM notes WHERE user_id=?", (source_user_id,))
        conn.execute("DELETE FROM recommendation_events WHERE user_id=?", (source_user_id,))
        conn.execute("""INSERT OR REPLACE INTO video_reactions(user_id,video_id,rating,item_json,created_at)
                       SELECT ?,video_id,rating,item_json,created_at FROM video_reactions WHERE user_id=?""",
                     (target_user_id, source_user_id))
        conn.execute("DELETE FROM video_reactions WHERE user_id=?", (source_user_id,))
        conn.execute("DELETE FROM recommendation_cursors WHERE user_id=?", (source_user_id,))
        conn.execute("DELETE FROM youtube_subscriptions WHERE user_id=?", (source_user_id,))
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


# ---- Session backup: survives a wiped database (free Render has no persistent disk) ----

def _items(conn: sqlite3.Connection, sql: str, args: tuple, limit_fields=("videoId", "title", "channelId",
           "channelTitle", "categoryId", "duration", "thumbnail", "publishedAt")) -> list[dict[str, Any]]:
    result = []
    for row in conn.execute(sql, args).fetchall():
        try:
            item = json.loads(row["item_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(item, dict) and item.get("videoId"):
            compact = {k: item.get(k) for k in limit_fields if item.get(k)}
            if "title" in compact:
                compact["title"] = str(compact["title"])[:90]
            extra = {k: row[k] for k in row.keys() if k not in ("item_json",)}
            result.append({**compact, **{"_" + k: v for k, v in extra.items()}})
    return result


def export_account_backup(account_id: str) -> dict[str, Any] | None:
    """Compact snapshot of the account, its Google link and its strongest signals."""
    with connect() as conn:
        account = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        oauth = [dict(r) for r in conn.execute(
            "SELECT provider,subject,email,display_name,refresh_token_enc,scopes FROM oauth_accounts WHERE account_id=?",
            (account_id,)).fetchall()]
        searches = [dict(r) for r in conn.execute(
            "SELECT query,MAX(created_at) AS t,COUNT(*) AS n FROM user_interest_log WHERE user_id=? "
            "GROUP BY lower(query) ORDER BY t DESC LIMIT 25", (account_id,)).fetchall()]
        likes = _items(conn, "SELECT item_json,rating,created_at FROM video_reactions WHERE user_id=? "
                             "ORDER BY created_at DESC LIMIT 40", (account_id,))
        favorites = _items(conn, "SELECT item_json,created_at FROM favorites WHERE user_id=? ORDER BY created_at DESC LIMIT 30", (account_id,))
        later = _items(conn, "SELECT item_json,created_at FROM watch_later WHERE user_id=? ORDER BY created_at DESC LIMIT 30", (account_id,))
        history = _items(conn, "SELECT item_json,watched_at FROM history WHERE user_id=? ORDER BY watched_at DESC LIMIT 40", (account_id,))
        subs = [dict(r) for r in conn.execute(
            "SELECT channel_id,title FROM youtube_subscriptions WHERE user_id=? LIMIT 80", (account_id,)).fetchall()]
    acc = dict(account) if account else None
    return {
        "v": 1,
        "user": account_id,
        "account": {k: acc.get(k) for k in ("id", "username", "username_norm", "password_hash", "email",
                                             "display_name", "avatar_url", "created_at")} if acc else None,
        "oauth": oauth, "searches": searches, "likes": likes, "favorites": favorites,
        "later": later, "history": history, "subs": subs,
    }


def import_account_backup(data: dict[str, Any]) -> str | None:
    """Recreate a wiped account (or Telegram-only user data) from a snapshot.

    Existing rows are never overwritten, so restoring on a healthy database is harmless.
    """
    acc = data.get("account") or {}
    account_id = str(acc.get("id") or data.get("user") or "")
    if not account_id or len(account_id) > 80:
        return None
    now = time.time()
    with connect() as conn:
        exists = conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone()
        if acc and account_id.startswith("acct_") and not exists:
            username = str(acc.get("username") or account_id[-10:])
            norm = str(acc.get("username_norm") or username.casefold())
            if conn.execute("SELECT 1 FROM accounts WHERE username_norm=?", (norm,)).fetchone():
                norm = f"{norm}_{account_id[-4:]}"
                username = f"{username}_{account_id[-4:]}"
            conn.execute(
                "INSERT INTO accounts(id,username,username_norm,password_hash,email,display_name,avatar_url,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (account_id, username, norm, acc.get("password_hash"), acc.get("email"), acc.get("display_name"),
                 acc.get("avatar_url"), float(acc.get("created_at") or now)))
        for row in (data.get("oauth") or []) if acc else []:
            if not row.get("provider") or not row.get("subject"):
                continue
            conn.execute(
                "INSERT OR IGNORE INTO oauth_accounts(provider,subject,account_id,email,display_name,access_token_enc,"
                "refresh_token_enc,token_expires_at,scopes,updated_at) VALUES(?,?,?,?,?,NULL,?,0,?,?)",
                (row["provider"], row["subject"], account_id, row.get("email"), row.get("display_name"),
                 row.get("refresh_token_enc"), row.get("scopes") or "", now))
        has_signals = conn.execute("SELECT 1 FROM user_interest_log WHERE user_id=? LIMIT 1", (account_id,)).fetchone()
        if not has_signals:
            for row in data.get("searches") or []:
                for _ in range(max(1, min(int(row.get("n") or 1), 5))):
                    conn.execute("INSERT INTO user_interest_log(user_id,query,created_at) VALUES(?,?,?)",
                                 (account_id, str(row.get("query") or "")[:100], float(row.get("t") or now)))

        def _restore(table: str, items: list, time_col: str, extra: str = "", extra_key: str = "") -> None:
            for item in items or []:
                video_id = str(item.get("videoId") or "")
                if len(video_id) != 11:
                    continue
                stamp = float(item.get("_" + time_col) or now)
                clean = {k: v for k, v in item.items() if not k.startswith("_")}
                if extra:
                    rating = item.get("_" + extra_key)
                    if rating not in ("like", "dislike"):
                        continue
                    conn.execute(f"INSERT OR IGNORE INTO {table}(user_id,video_id,{extra},item_json,{time_col}) VALUES(?,?,?,?,?)",
                                 (account_id, video_id, rating, json.dumps(clean, ensure_ascii=False), stamp))
                else:
                    conn.execute(f"INSERT OR IGNORE INTO {table}(user_id,video_id,item_json,{time_col}) VALUES(?,?,?,?)",
                                 (account_id, video_id, json.dumps(clean, ensure_ascii=False), stamp))

        _restore("video_reactions", data.get("likes"), "created_at", "rating", "rating")
        _restore("favorites", data.get("favorites"), "created_at")
        _restore("watch_later", data.get("later"), "created_at")
        _restore("history", data.get("history"), "watched_at")
        for row in data.get("subs") or []:
            if row.get("channel_id"):
                conn.execute("INSERT OR IGNORE INTO youtube_subscriptions(user_id,channel_id,subscription_id,title,thumbnail,updated_at) "
                             "VALUES(?,?,NULL,?,'',?)", (account_id, row["channel_id"], row.get("title") or "", now))
    return account_id


def clear_history(user_id: str, video_id: str | None = None) -> None:
    with connect() as conn:
        if video_id:
            conn.execute("DELETE FROM history WHERE user_id=? AND video_id=?", (user_id, video_id))
        else:
            conn.execute("DELETE FROM history WHERE user_id=?", (user_id,))


def search_cached_videos(query: str, limit: int = 24) -> list[dict[str, Any]]:
    """Offline fallback: match words against cached video metadata."""
    words = [w for w in query.casefold().split() if len(w) >= 2][:5]
    if not words:
        return []
    with connect() as conn:
        rows = conn.execute("SELECT payload FROM video_cache WHERE cache_key LIKE 'vmeta::%' AND expires_at>? LIMIT 5000",
                            (time.time() - 7 * 86400,)).fetchall()
    scored = []
    for row in rows:
        try:
            item = json.loads(row["payload"])
        except (TypeError, json.JSONDecodeError):
            continue
        text = f"{item.get('title', '')} {item.get('channelTitle', '')} {' '.join(item.get('tags') or [])}".casefold()
        hits = sum(1 for w in words if w in text)
        if hits:
            scored.append((hits, int(item.get("viewCount") or 0), item))
    scored.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return [r[2] for r in scored[:limit]]


def watch_stats(user_id: str) -> dict[str, Any]:
    """Watch time today / 7 days / 30 days, by day, and top channels."""
    now = time.time()
    since = now - 30 * 86400
    with connect() as conn:
        rows = conn.execute("SELECT video_id,event_type,item_json,watch_seconds,created_at FROM recommendation_events "
                            "WHERE user_id=? AND created_at>? AND event_type IN ('watch_progress','completed','liked','open')",
                            (user_id, since)).fetchall()
        searches = conn.execute("SELECT COUNT(*) FROM user_interest_log WHERE user_id=? AND created_at>?", (user_id, since)).fetchone()[0]
    tz = ZoneInfo("Asia/Tashkent")
    today = datetime.fromtimestamp(now, tz).date()
    by_day: dict[str, float] = {}
    channels: dict[str, dict[str, Any]] = {}
    totals = {"today": 0.0, "week": 0.0, "month": 0.0}
    videos, completed, liked = set(), 0, 0
    for r in rows:
        t = float(r["created_at"]); d = datetime.fromtimestamp(t, tz).date()
        if r["event_type"] == "open":
            videos.add(r["video_id"])
        elif r["event_type"] == "completed":
            completed += 1
        elif r["event_type"] == "liked":
            liked += 1
        if r["event_type"] != "watch_progress":
            continue
        sec = float(r["watch_seconds"] or 0)
        totals["month"] += sec
        if (today - d).days < 7:
            totals["week"] += sec
            by_day[d.isoformat()] = by_day.get(d.isoformat(), 0) + sec
        if d == today:
            totals["today"] += sec
        try:
            item = json.loads(r["item_json"])
        except (TypeError, json.JSONDecodeError):
            item = {}
        cid = item.get("channelId") or ""
        if cid:
            c = channels.setdefault(cid, {"channelId": cid, "title": item.get("channelTitle") or "", "seconds": 0})
            c["seconds"] += sec
    days = []
    for i in range(6, -1, -1):
        d = datetime.fromtimestamp(now - i * 86400, tz).date()
        days.append({"date": d.isoformat(), "seconds": round(by_day.get(d.isoformat(), 0))})
    top = sorted(channels.values(), key=lambda c: c["seconds"], reverse=True)[:5]
    return {"totals": {k: round(v) for k, v in totals.items()}, "days": days, "topChannels": top,
            "videosOpened": len(videos), "completed": completed, "liked": liked, "searches": searches}
