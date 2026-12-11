"""VideoHub v10 — server features.

* Postgres snapshot sync: if DATABASE_URL is set, the whole SQLite file is saved to
  Postgres (Neon / Supabase / Render) every few minutes and restored on startup, so
  sessions, history and likes survive restarts of free Render.
* Admin alerts in Telegram (ADMIN_CHAT_ID): server errors, YouTube quota running out.
* Hidden channels: never shown in recommendations, search, trending.
* Channel bells: the bot sends a message when a followed channel uploads a new video.
* Quota info for the settings screen.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import os
import sqlite3
import tempfile
import time
import traceback
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .config import settings
from .db import connect, get_youtube_quota_status
from .security import current_user

router = APIRouter()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "").strip()
SYNC_SECONDS = max(60, int(os.getenv("DB_SYNC_SECONDS", "180")))
ALERT_CHECK_SECONDS = max(600, int(os.getenv("CHANNEL_ALERT_MINUTES", "30")) * 60)


# ----------------------------------------------------------------------------- tables
def init_v10() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS blocked_channels (
                user_id TEXT NOT NULL, channel_id TEXT NOT NULL, title TEXT,
                created_at REAL NOT NULL, PRIMARY KEY (user_id, channel_id));
            CREATE TABLE IF NOT EXISTS muted_terms (
                user_id TEXT NOT NULL, term TEXT NOT NULL, created_at REAL NOT NULL,
                PRIMARY KEY (user_id, term));
            CREATE TABLE IF NOT EXISTS channel_alerts (
                user_id TEXT NOT NULL, chat_id TEXT NOT NULL, channel_id TEXT NOT NULL,
                title TEXT, last_video_id TEXT, checked_at REAL NOT NULL DEFAULT 0,
                created_at REAL NOT NULL, PRIMARY KEY (user_id, channel_id));
            """
        )
        # Channels already hidden with "Не рекомендовать канал" before v10.
        try:
            conn.execute(
                """INSERT OR IGNORE INTO blocked_channels(user_id, channel_id, title, created_at)
                   SELECT user_id, json_extract(item_json,'$.channelId'), json_extract(item_json,'$.channelTitle'), MAX(created_at)
                   FROM recommendation_events WHERE event_type='channel_not_interested'
                     AND COALESCE(json_extract(item_json,'$.channelId'),'')<>''
                   GROUP BY user_id, json_extract(item_json,'$.channelId')""")
        except sqlite3.Error:
            pass


def _has_columns(conn: sqlite3.Connection, table: str, cols: set[str]) -> bool:
    try:
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        return cols <= have
    except Exception:
        return False


def blocked_ids(user_id: str) -> set[str]:
    with connect() as conn:
        return {r[0] for r in conn.execute("SELECT channel_id FROM blocked_channels WHERE user_id=?", (user_id,))}


def drop_blocked(user_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        ids = blocked_ids(user_id)
    except Exception:
        return items
    if not ids:
        return items
    return [i for i in items if i.get("channelId") not in ids]


class ChannelPayload(BaseModel):
    channelId: str = Field(pattern=r"^UC[A-Za-z0-9_-]{22}$")
    title: str = Field(default="", max_length=200)


@router.get("/api/blocked-channels")
async def blocked_list(user_id: str = Depends(current_user)) -> dict[str, Any]:
    with connect() as conn:
        rows = conn.execute("SELECT channel_id, title, created_at FROM blocked_channels WHERE user_id=? ORDER BY created_at DESC", (user_id,)).fetchall()
    return {"items": [{"channelId": r[0], "title": r[1] or "", "createdAt": r[2]} for r in rows]}


@router.post("/api/blocked-channels")
async def blocked_add(p: ChannelPayload, user_id: str = Depends(current_user)) -> dict[str, bool]:
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO blocked_channels VALUES (?,?,?,?)", (user_id, p.channelId, p.title, time.time()))
    return {"ok": True}


@router.delete("/api/blocked-channels/{channel_id}")
async def blocked_remove(channel_id: str, user_id: str = Depends(current_user)) -> dict[str, bool]:
    with connect() as conn:
        conn.execute("DELETE FROM blocked_channels WHERE user_id=? AND channel_id=?", (user_id, channel_id))
        conn.execute("DELETE FROM recommendation_events WHERE user_id=? AND event_type='channel_not_interested' AND json_extract(item_json,'$.channelId')=?", (user_id, channel_id))
    return {"ok": True}


# ----------------------------------------------------------------------------- channel bells
def _chat_id(request: Request) -> str | None:
    """Telegram chat id of the person (private chat id == user id)."""
    import json
    from urllib.parse import parse_qsl
    raw = request.headers.get("X-Telegram-Init-Data") or ""
    try:
        from .security import telegram_user_id
        uid = telegram_user_id(raw, request)  # validates the signature
        if uid and uid.isdigit():
            return uid
        user = json.loads(dict(parse_qsl(raw)).get("user", "{}"))
        return str(user.get("id")) if user.get("id") else None
    except Exception:
        return None


@router.get("/api/channel-alerts")
async def alerts_list(user_id: str = Depends(current_user)) -> dict[str, Any]:
    with connect() as conn:
        rows = conn.execute("SELECT channel_id, title FROM channel_alerts WHERE user_id=? ORDER BY created_at DESC", (user_id,)).fetchall()
    return {"items": [{"channelId": r[0], "title": r[1] or ""} for r in rows], "botReady": bool(settings.bot_token)}


@router.post("/api/channel-alerts")
async def alerts_add(p: ChannelPayload, request: Request, user_id: str = Depends(current_user)) -> dict[str, Any]:
    chat = _chat_id(request)
    if not chat:
        raise HTTPException(400, "Уведомления работают только внутри Telegram.")
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM channel_alerts WHERE user_id=?", (user_id,)).fetchone()[0]
        if n >= 30:
            raise HTTPException(400, "Можно включить колокольчик максимум для 30 каналов.")
        conn.execute(
            "INSERT OR REPLACE INTO channel_alerts(user_id, chat_id, channel_id, title, last_video_id, checked_at, created_at) "
            "VALUES (?,?,?,?,(SELECT last_video_id FROM channel_alerts WHERE channel_id=? AND last_video_id IS NOT NULL LIMIT 1),0,?)",
            (user_id, chat, p.channelId, p.title, p.channelId, time.time()),
        )
    return {"ok": True}


@router.delete("/api/channel-alerts/{channel_id}")
async def alerts_remove(channel_id: str, user_id: str = Depends(current_user)) -> dict[str, bool]:
    with connect() as conn:
        conn.execute("DELETE FROM channel_alerts WHERE user_id=? AND channel_id=?", (user_id, channel_id))
    return {"ok": True}


async def tg_send(chat_id: str, text: str, button: tuple[str, str] | None = None) -> bool:
    if not settings.bot_token or not chat_id:
        return False
    body: dict[str, Any] = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": False}
    if button and settings.webapp_url.startswith("https://"):
        body["reply_markup"] = {"inline_keyboard": [[{"text": button[0], "web_app": {"url": button[1]}}]]}
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(f"https://api.telegram.org/bot{settings.bot_token}/sendMessage", json=body)
            return r.status_code == 200
    except Exception:
        return False


async def check_channel_uploads_once() -> int:
    """One pass: 1 quota unit per channel (playlistItems). Returns messages sent."""
    if not settings.youtube_api_key:
        return 0
    with connect() as conn:
        channels = [r[0] for r in conn.execute(
            "SELECT channel_id FROM channel_alerts GROUP BY channel_id ORDER BY MIN(checked_at) LIMIT 40")]
    sent = 0
    async with httpx.AsyncClient(timeout=20) as client:
        for ch in channels:
            try:
                r = await client.get("https://www.googleapis.com/youtube/v3/playlistItems", params={
                    "part": "snippet", "playlistId": "UU" + ch[2:], "maxResults": 1, "key": settings.youtube_api_key})
                items = r.json().get("items", []) if r.status_code == 200 else []
            except Exception:
                items = []
            now = time.time()
            if not items:
                with connect() as conn:
                    conn.execute("UPDATE channel_alerts SET checked_at=? WHERE channel_id=?", (now, ch))
                continue
            sn = items[0]["snippet"]
            vid = sn.get("resourceId", {}).get("videoId")
            with connect() as conn:
                subs = conn.execute("SELECT user_id, chat_id, last_video_id FROM channel_alerts WHERE channel_id=?", (ch,)).fetchall()
                conn.execute("UPDATE channel_alerts SET checked_at=?, last_video_id=? WHERE channel_id=?", (now, vid, ch))
            for _uid, chat, last in subs:
                if last and last != vid:  # first check only remembers the latest video
                    url = settings.webapp_url.rstrip("/") + f"/#/watch?v={vid}"
                    ok = await tg_send(chat, f"🔔 Новое видео на канале «{sn.get('channelTitle', '')}»\n\n{sn.get('title', '')}\nhttps://youtu.be/{vid}", ("▶ Смотреть в VideoHub", url))
                    sent += int(ok)
            await asyncio.sleep(0.3)
    return sent


async def _alerts_loop() -> None:
    await asyncio.sleep(90)
    while True:
        try:
            await check_channel_uploads_once()
        except Exception as exc:
            await admin_alert("bell", f"Ошибка проверки новых видео: {exc}")
        await asyncio.sleep(ALERT_CHECK_SECONDS)


# ----------------------------------------------------------------------------- admin alerts
_last_alert: dict[str, float] = {}


async def admin_alert(key: str, text: str, every: int = 1800) -> None:
    if not ADMIN_CHAT_ID:
        return
    now = time.time()
    if now - _last_alert.get(key, 0) < every:
        return
    _last_alert[key] = now
    await tg_send(ADMIN_CHAT_ID, f"⚠️ VideoHub\n{text}")


async def report_exception(request: Request, exc: BaseException) -> None:
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-1500:]
    await admin_alert(f"err:{type(exc).__name__}:{request.url.path}", f"Ошибка сервера на {request.method} {request.url.path}\n{type(exc).__name__}: {exc}\n\n{tb}", every=900)


async def check_quota_alert(user_id: str) -> None:
    try:
        q = get_youtube_quota_status(user_id)
    except Exception:
        return
    if q["remainingProjectSearches"] <= max(5, settings.youtube_project_search_limit // 10):
        await admin_alert("quota-search", f"Поиск YouTube почти исчерпан: осталось {q['remainingProjectSearches']} из {settings.youtube_project_search_limit} на сегодня.", every=6 * 3600)
    if q["remainingProjectSharedUnits"] <= settings.youtube_daily_shared_units // 10:
        await admin_alert("quota-units", f"Квота YouTube API почти исчерпана: осталось {q['remainingProjectSharedUnits']} единиц.", every=6 * 3600)


@router.get("/api/quota")
async def quota(user_id: str = Depends(current_user)) -> dict[str, Any]:
    q = get_youtube_quota_status(user_id)
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    pt = datetime.now(ZoneInfo("America/Los_Angeles"))
    reset = (pt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return {**q, "projectSearchLimit": settings.youtube_project_search_limit,
            "userSearchLimit": settings.daily_search_limit,
            "sharedUnitsLimit": settings.youtube_daily_shared_units,
            "resetInSeconds": int((reset - pt).total_seconds()),
            "dbSync": bool(DATABASE_URL), "adminAlerts": bool(ADMIN_CHAT_ID)}


# ----------------------------------------------------------------------------- Postgres snapshot
def _pg():
    import psycopg  # installed from requirements; only used when DATABASE_URL is set
    url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    return psycopg.connect(url, connect_timeout=15, autocommit=True)


def _snapshot_bytes() -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as tmp:
        path = tmp.name
    try:
        src = sqlite3.connect(settings.database_path, timeout=15)
        dst = sqlite3.connect(path)
        with dst:
            src.backup(dst)  # consistent copy even while the app writes
        src.close(); dst.close()
        with open(path, "rb") as f:
            return gzip.compress(f.read(), 6)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def restore_from_postgres() -> str:
    """Called before init_db. Restores the saved database if the local one is missing/empty."""
    if not DATABASE_URL:
        return "off"
    try:
        local = settings.database_path
        if os.path.exists(local) and os.path.getsize(local) > 200_000 and os.getenv("DB_FORCE_RESTORE") != "1":
            return "local-kept"
        with _pg() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS vh_snapshot (id INT PRIMARY KEY, data BYTEA NOT NULL, updated_at DOUBLE PRECISION NOT NULL)")
            row = conn.execute("SELECT data FROM vh_snapshot WHERE id=1").fetchone()
        if not row:
            return "empty"
        tmp = local + ".restore"
        with open(tmp, "wb") as f:
            f.write(gzip.decompress(bytes(row[0])))
        sqlite3.connect(tmp).execute("PRAGMA integrity_check").fetchone()
        os.replace(tmp, local)
        return "restored"
    except Exception as exc:
        print(f"Postgres restore failed: {exc}")
        return f"error: {exc}"


_last_hash = ""


def save_to_postgres(force: bool = False) -> bool:
    global _last_hash
    if not DATABASE_URL or not os.path.exists(settings.database_path):
        return False
    data = _snapshot_bytes()
    h = hashlib.sha256(data).hexdigest()
    if h == _last_hash and not force:
        return False
    with _pg() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS vh_snapshot (id INT PRIMARY KEY, data BYTEA NOT NULL, updated_at DOUBLE PRECISION NOT NULL)")
        conn.execute("INSERT INTO vh_snapshot(id, data, updated_at) VALUES (1, %s, %s) ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data, updated_at=EXCLUDED.updated_at", (data, time.time()))
    _last_hash = h
    return True


async def _sync_loop() -> None:
    while True:
        await asyncio.sleep(SYNC_SECONDS)
        try:
            await asyncio.to_thread(save_to_postgres)
        except Exception as exc:
            await admin_alert("pg", f"Не удалось сохранить базу в Postgres: {exc}", every=3600)


def start_background(loop: asyncio.AbstractEventLoop) -> None:
    if DATABASE_URL:
        loop.create_task(_sync_loop())
    if settings.bot_token and settings.youtube_api_key:
        loop.create_task(_alerts_loop())


# ----------------------------------------------------------------------------- v11: interests, channel visits
def muted_terms(user_id: str) -> list[str]:
    try:
        with connect() as conn:
            return [r[0] for r in conn.execute("SELECT term FROM muted_terms WHERE user_id=?", (user_id,))]
    except sqlite3.Error:
        return []


class VisitPayload(BaseModel):
    channelId: str = Field(pattern=r"^UC[A-Za-z0-9_-]{22}$")
    channelTitle: str = Field(default="", max_length=200)
    kind: str = Field(default="channel_visit", pattern="^(channel_visit|subscribe)$")


@router.post("/api/channel-visit")
async def channel_visit(p: VisitPayload, user_id: str = Depends(current_user)) -> dict[str, bool]:
    import json
    with connect() as conn:
        last = conn.execute("SELECT MAX(created_at) FROM recommendation_events WHERE user_id=? AND video_id=? AND event_type=?",
                            (user_id, "ch:" + p.channelId, p.kind)).fetchone()[0] or 0
        if time.time() - last > 600:  # one visit per 10 minutes counts
            conn.execute("INSERT INTO recommendation_events(user_id, video_id, event_type, item_json, created_at) VALUES (?,?,?,?,?)",
                         (user_id, "ch:" + p.channelId, p.kind, json.dumps({"channelId": p.channelId, "channelTitle": p.channelTitle}, ensure_ascii=False), time.time()))
    return {"ok": True}


@router.get("/api/interests")
async def interests(user_id: str = Depends(current_user)) -> dict[str, Any]:
    from .db import get_recommendation_signals
    from .recommendations import build_profile, STOP_WORDS as STOPWORDS_SAFE
    signals = get_recommendation_signals(user_id)
    signals["muted"] = muted_terms(user_id)
    prof = build_profile(signals)
    titles: dict[str, str] = {}
    for row in signals.get("events", []):
        try:
            import json
            it = json.loads(row.get("item_json") or "{}")
            if it.get("channelId"):
                titles.setdefault(it["channelId"], it.get("channelTitle") or "")
        except Exception:
            pass
    for r in signals.get("subscriptions", []):
        titles.setdefault(str(r.get("channel_id")), r.get("title") or "")
    terms = [(w, round(v, 1)) for w, v in prof["positive"].most_common(60) if len(w) > 2 and w not in STOPWORDS_SAFE][:24]
    chans = sorted(prof["channelAffinity"].items(), key=lambda kv: -kv[1])[:12]
    cats = {"1": "Фильмы и анимация", "2": "Авто", "10": "Музыка", "15": "Животные", "17": "Спорт", "19": "Путешествия",
            "20": "Игры", "22": "Блоги", "23": "Юмор", "24": "Развлечения", "25": "Новости", "26": "Хобби и стиль",
            "27": "Образование", "28": "Наука и техника"}
    total_cat = sum(prof["positiveCategories"].values()) or 1
    lang_names = {"cyr": "Русский и кириллица", "lat": "Латиница (англ., узб. и др.)", "cjk": "Китайский, японский, корейский",
                  "deva": "Хинди", "arab": "Арабский", "thai": "Тайский", "other": "Другие"}
    return {
        "terms": [{"term": w, "weight": v} for w, v in terms],
        "channels": [{"channelId": c, "title": titles.get(c, ""), "score": round(a, 2)} for c, a in chans if a > 0],
        "categories": [{"id": k, "title": cats.get(k, k), "share": round(v / total_cat, 3)} for k, v in prof["positiveCategories"].most_common(8)],
        "languages": [{"code": k, "title": lang_names.get(k, k), "share": round(v, 3)} for k, v in sorted(prof["langShare"].items(), key=lambda kv: -kv[1])],
        "lengths": prof.get("lengthShare") or {},
        "muted": muted_terms(user_id),
        "signals": {"events": len(signals.get("events", [])), "likes": len(prof["likedIds"]), "subscriptions": len(signals.get("subscriptions", [])), "searches": len(signals.get("searches", []))},
    }


class TermPayload(BaseModel):
    term: str = Field(min_length=2, max_length=60)


@router.post("/api/interests/mute")
async def mute_term(p: TermPayload, user_id: str = Depends(current_user)) -> dict[str, bool]:
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO muted_terms VALUES (?,?,?)", (user_id, p.term.strip().casefold(), time.time()))
    return {"ok": True}


@router.delete("/api/interests/mute/{term}")
async def unmute_term(term: str, user_id: str = Depends(current_user)) -> dict[str, bool]:
    with connect() as conn:
        conn.execute("DELETE FROM muted_terms WHERE user_id=? AND term=?", (user_id, term.casefold()))
    return {"ok": True}
