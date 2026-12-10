import re
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import settings
from .db import (
    add_favorite,
    get_cache,
    init_db,
    list_favorites,
    list_history,
    remove_favorite,
    reserve_search,
    save_history,
    get_note,
    save_note,
    add_watch_later,
    list_watch_later,
    remove_watch_later,
    set_cache,
    list_search_interests,
    record_search_interest,
)
from .security import current_user
from .auth import router as auth_router

BASE_DIR = __import__("pathlib").Path(__file__).resolve().parent
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
app = FastAPI(title="VideoHub API", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.include_router(auth_router)
POLICY_VERSION = "2026-12-03"


@app.middleware("http")
async def require_policy_acceptance(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.headers.get("X-VideoHub-Policy") != POLICY_VERSION:
        return JSONResponse({"detail": "Сначала прими Политику конфиденциальности VideoHub."}, status_code=428)
    return await call_next(request)


@app.on_event("startup")
def startup() -> None:
    init_db()


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/privacy")
async def privacy() -> HTMLResponse:
    page = (BASE_DIR / "static" / "privacy.html").read_text(encoding="utf-8")
    contact = settings.support_email or "не указан — владелец сервиса должен заполнить SUPPORT_EMAIL перед публикацией"
    return HTMLResponse(page.replace("{{SUPPORT_EMAIL}}", contact))


@app.get("/terms")
async def terms() -> FileResponse:
    return FileResponse(BASE_DIR / "static" / "terms.html")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "app": "VideoHub"}


@app.get("/api/status")
async def status(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return {
        "ready": bool(settings.youtube_api_key),
        "searchLimit": settings.daily_search_limit,
        "message": "Поиск подключён" if settings.youtube_api_key else "Добавь YOUTUBE_API_KEY в .env",
    }


def _personalize_search_order(items: list[dict[str, Any]], user_id: str, current_query: str) -> list[dict[str, Any]]:
    """Keep YouTube relevance, but gently prioritize results matching past interests."""
    from collections import Counter
    import re as _re

    stop_words = {
        "the", "and", "for", "with", "this", "that", "from", "что", "как", "это", "для", "или",
        "видео", "новый", "новая", "новое", "лучший", "лучшие", "официальный", "official",
        "смотреть", "полная", "версия", "часть", "серия", "выпуск", "на", "по", "из", "про", "в", "и", "а",
    }
    interest_terms: Counter[str] = Counter()
    for phrase in list_search_interests(user_id, limit=8):
        if phrase.casefold() == current_query.casefold():
            continue
        interest_terms.update(word for word in _re.findall(r"[a-zа-яё0-9]{3,}", phrase.lower()) if word not in stop_words)
    for watched in list_history(user_id, limit=20):
        title = str(watched.get("title", "")).lower()
        interest_terms.update(word for word in _re.findall(r"[a-zа-яё0-9]{3,}", title) if word not in stop_words)
    if not interest_terms:
        return items

    def score(item: dict[str, Any]) -> int:
        title = str(item.get("title", "")).lower()
        channel = str(item.get("channelTitle", "")).lower()
        description = str(item.get("description", "")).lower()
        value = 0
        for term, frequency in interest_terms.most_common(20):
            weight = min(frequency, 3)
            if term in title:
                value += 3 * weight
            elif term in channel:
                value += 2 * weight
            elif term in description:
                value += weight
        return value

    indexed = list(enumerate(items))
    indexed.sort(key=lambda pair: (-score(pair[1]), pair[0]))
    return [item for _index, item in indexed]


@app.get("/api/search")
async def search_videos(
    q: str = Query(min_length=2, max_length=100),
    page_token: str | None = Query(default=None, alias="pageToken", max_length=300),
    kind: str = Query(default="videos", pattern="^(videos|shorts)$"),
    user_id: str = Depends(current_user),
) -> dict[str, Any]:
    if not settings.youtube_api_key:
        raise HTTPException(status_code=503, detail="Добавь YOUTUBE_API_KEY в файл .env, чтобы включить поиск.")

    clean_query = " ".join(q.split()).strip()
    if len(clean_query) < 2:
        raise HTTPException(status_code=400, detail="Введи хотя бы 2 символа.")
    if not page_token:
        record_search_interest(user_id, clean_query)
    cache_key = f"{kind}::{clean_query.casefold()}::{page_token or 'first'}"
    cached = get_cache(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    try:
        remaining = reserve_search(user_id, clean_query, settings.daily_search_limit)
    except ValueError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc))

    params: dict[str, Any] = {
        "part": "snippet",
        "q": clean_query,
        "type": "video",
        "maxResults": 24,
        "safeSearch": "strict",
        "key": settings.youtube_api_key,
    }
    if kind == "shorts":
        # YouTube Data API doesn't expose a dedicated Shorts feed. This uses its
        # short-duration filter as a discovery approximation, not a guarantee.
        params["videoDuration"] = "short"
        params["videoEmbeddable"] = "true"
        params["q"] = clean_query if clean_query else "#Shorts"
    if page_token:
        params["pageToken"] = page_token

    try:
        async with httpx.AsyncClient(timeout=18) as client:
            response = await client.get("https://www.googleapis.com/youtube/v3/search", params=params)
        data = response.json()
    except (httpx.RequestError, ValueError):
        raise HTTPException(status_code=502, detail="Не удалось связаться с YouTube. Проверь интернет и попробуй ещё раз.")

    if response.is_error or "error" in data:
        api_message = data.get("error", {}).get("message", "Ошибка YouTube Data API")
        reason = ""
        try:
            reason = data["error"]["errors"][0].get("reason", "")
        except (KeyError, IndexError, TypeError):
            pass
        if reason in {"quotaExceeded", "dailyLimitExceeded"}:
            raise HTTPException(status_code=429, detail="YouTube исчерпал квоту поиска на сегодня. Лимит сбросится после обновления квоты.")
        if response.status_code in {400, 403}:
            raise HTTPException(status_code=502, detail=f"YouTube API отклонил запрос: {api_message}")
        raise HTTPException(status_code=502, detail=f"Ошибка YouTube: {api_message}")

    items: list[dict[str, Any]] = []
    for result in data.get("items", []):
        video_id = result.get("id", {}).get("videoId")
        snippet = result.get("snippet", {})
        if not video_id:
            continue
        thumbs = snippet.get("thumbnails", {})
        thumbnail = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
        items.append({
            "videoId": video_id,
            "title": snippet.get("title", "Без названия"),
            "description": snippet.get("description", ""),
            "channelTitle": snippet.get("channelTitle", "Канал YouTube"),
            "channelId": snippet.get("channelId", ""),
            "publishedAt": snippet.get("publishedAt", ""),
            "thumbnail": thumbnail,
            "kind": kind,
        })

    items = _personalize_search_order(items, user_id, clean_query)
    payload = {
        "items": items,
        "nextPageToken": data.get("nextPageToken"),
        "cached": False,
        "remainingAppSearches": remaining,
        "source": "YouTube",
        "kind": kind,
        "notice": "Короткие ролики до 4 минут; не каждый результат обязательно является Shorts." if kind == "shorts" else None,
    }
    set_cache(cache_key, payload, settings.cache_ttl_seconds)
    return payload


class VideoPayload(BaseModel):
    videoId: str = Field(min_length=11, max_length=11)
    title: str = Field(default="Видео", max_length=300)
    description: str = Field(default="", max_length=1000)
    channelTitle: str = Field(default="Канал YouTube", max_length=200)
    publishedAt: str = Field(default="", max_length=40)
    thumbnail: str = Field(default="", max_length=1000)
    kind: str = Field(default="videos", pattern="^(videos|shorts)$")

    def checked(self) -> dict[str, Any]:
        data = self.model_dump()
        if not VIDEO_ID_RE.fullmatch(data["videoId"]):
            raise HTTPException(status_code=400, detail="Некорректный ID видео.")
        return data


@app.get("/api/history")
async def history(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return {"items": list_history(user_id)}


@app.post("/api/history")
async def history_add(video: VideoPayload, user_id: str = Depends(current_user)) -> dict[str, bool]:
    save_history(user_id, video.checked())
    return {"ok": True}


@app.get("/api/favorites")
async def favorites(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return {"items": list_favorites(user_id)}


@app.post("/api/favorites")
async def favorite_add(video: VideoPayload, user_id: str = Depends(current_user)) -> dict[str, bool]:
    add_favorite(user_id, video.checked())
    return {"ok": True}


@app.delete("/api/favorites/{video_id}")
async def favorite_delete(video_id: str, user_id: str = Depends(current_user)) -> dict[str, bool]:
    if not VIDEO_ID_RE.fullmatch(video_id):
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    remove_favorite(user_id, video_id)
    return {"ok": True}


class NotePayload(BaseModel):
    note: str = Field(default="", max_length=4000)


@app.get("/api/notes/{video_id}")
async def note_get(video_id: str, user_id: str = Depends(current_user)) -> dict[str, str]:
    if not VIDEO_ID_RE.fullmatch(video_id):
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    return {"note": get_note(user_id, video_id)}


@app.put("/api/notes/{video_id}")
async def note_put(video_id: str, payload: NotePayload, user_id: str = Depends(current_user)) -> dict[str, bool]:
    if not VIDEO_ID_RE.fullmatch(video_id):
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    save_note(user_id, video_id, payload.note)
    return {"ok": True}


# --------------------------- Watch later (VideoHub) ---------------------------

@app.get("/api/watch-later")
async def watch_later(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return {"items": list_watch_later(user_id)}


@app.post("/api/watch-later")
async def watch_later_add(video: VideoPayload, user_id: str = Depends(current_user)) -> dict[str, bool]:
    add_watch_later(user_id, video.checked())
    return {"ok": True}


@app.delete("/api/watch-later/{video_id}")
async def watch_later_delete(video_id: str, user_id: str = Depends(current_user)) -> dict[str, bool]:
    if not VIDEO_ID_RE.fullmatch(video_id):
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    remove_watch_later(user_id, video_id)
    return {"ok": True}


# ------------------- Cheap read-only YouTube Data API helpers -------------------
# videos.list / channels.list / commentThreads.list cost 1 quota unit each,
# so they are not counted against the app's search.list limit.

CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
CATEGORY_RE = re.compile(r"^\d{1,3}$")


async def _youtube_get(endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
    if not settings.youtube_api_key:
        raise HTTPException(status_code=503, detail="Добавь YOUTUBE_API_KEY в файл .env.")
    try:
        async with httpx.AsyncClient(timeout=18) as client:
            response = await client.get(f"https://www.googleapis.com/youtube/v3/{endpoint}",
                                        params={**params, "key": settings.youtube_api_key})
        data = response.json()
    except (httpx.RequestError, ValueError):
        raise HTTPException(status_code=502, detail="Не удалось связаться с YouTube.")
    if response.is_error or "error" in data:
        reason = ""
        try:
            reason = data["error"]["errors"][0].get("reason", "")
        except (KeyError, IndexError, TypeError):
            pass
        raise HTTPException(status_code=404 if response.status_code == 404 else 502,
                            detail=reason or data.get("error", {}).get("message", "Ошибка YouTube API"))
    return data


def _thumb(snippet: dict[str, Any]) -> str:
    thumbs = snippet.get("thumbnails", {})
    return (thumbs.get("maxres") or thumbs.get("standard") or thumbs.get("high")
            or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")


def _video_row(row: dict[str, Any]) -> dict[str, Any]:
    snippet = row.get("snippet", {})
    stats = row.get("statistics", {})
    return {
        "videoId": row.get("id"),
        "title": snippet.get("title", "Без названия"),
        "description": snippet.get("description", ""),
        "channelTitle": snippet.get("channelTitle", "Канал YouTube"),
        "channelId": snippet.get("channelId", ""),
        "publishedAt": snippet.get("publishedAt", ""),
        "thumbnail": _thumb(snippet),
        "duration": row.get("contentDetails", {}).get("duration", ""),
        "viewCount": stats.get("viewCount"),
        "likeCount": stats.get("likeCount"),
        "commentCount": stats.get("commentCount"),
        "liveBroadcastContent": snippet.get("liveBroadcastContent", "none"),
    }


@app.get("/api/trending")
async def trending(
    category: str | None = Query(default=None, max_length=3),
    page_token: str | None = Query(default=None, alias="pageToken", max_length=300),
    user_id: str = Depends(current_user),
) -> dict[str, Any]:
    if category and not CATEGORY_RE.fullmatch(category):
        raise HTTPException(status_code=400, detail="Некорректная категория.")
    cache_key = f"trending::{category or 'all'}::{page_token or 'first'}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    # No regionCode: do not pin the homepage popular feed to one country.
    params: dict[str, Any] = {"part": "snippet,statistics,contentDetails", "chart": "mostPopular",
                              "hl": "ru", "maxResults": 24}
    if category:
        params["videoCategoryId"] = category
    if page_token:
        params["pageToken"] = page_token
    try:
        data = await _youtube_get("videos", params)
    except HTTPException as exc:
        if exc.status_code in {404, 502} and category:
            # The chart isn't available for every category in every region.
            return {"items": [], "nextPageToken": None, "unavailable": True, "source": "YouTube"}
        raise
    payload = {"items": [_video_row(r) for r in data.get("items", [])],
               "nextPageToken": data.get("nextPageToken"), "source": "YouTube"}
    set_cache(cache_key, payload, settings.cache_ttl_seconds)
    return payload


@app.get("/api/recommendations")
async def recommendations(
    topic: str | None = Query(default=None, max_length=100),
    page_token: str | None = Query(default=None, alias="pageToken", max_length=300),
    user_id: str = Depends(current_user),
) -> dict[str, Any]:
    """Personalized search-based feed using the user's own searches and watch history."""
    from collections import Counter
    import re as _re

    chosen_topic = " ".join((topic or "").split()).strip()
    if chosen_topic and not page_token:
        record_search_interest(user_id, chosen_topic)
    if not chosen_topic:
        interests = list_search_interests(user_id, limit=1)
        if interests:
            chosen_topic = interests[0]
        else:
            # A first-time user has no query history yet. Learn from watched video titles.
            stop_words = {
                "the", "and", "for", "with", "this", "that", "from", "что", "как", "это", "для", "или",
                "видео", "новый", "новая", "новое", "лучший", "лучшие", "официальный", "official",
                "смотреть", "полная", "версия", "часть", "серия", "выпуск", "на", "по", "из", "про", "в", "и", "а",
            }
            words: Counter[str] = Counter()
            for watched in list_history(user_id, limit=30):
                title = str(watched.get("title", "")).lower()
                for word in _re.findall(r"[a-zа-яё0-9]{3,}", title):
                    if word not in stop_words:
                        words[word] += 1
            chosen_topic = " ".join(word for word, _ in words.most_common(3))

    if len(chosen_topic) < 2:
        fallback = await trending(category=None, page_token=None, user_id=user_id)
        fallback["personalized"] = False
        fallback["interest"] = None
        return fallback

    chosen_topic = chosen_topic[:100]
    cache_key = f"recommendations::{chosen_topic.casefold()}::{page_token or 'first'}"
    cached = get_cache(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    try:
        remaining = reserve_search(user_id, chosen_topic, settings.daily_search_limit)
    except ValueError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc))

    params: dict[str, Any] = {
        "part": "snippet", "q": chosen_topic, "type": "video", "maxResults": 24,
        "safeSearch": "strict", "order": "relevance",
    }
    if page_token:
        params["pageToken"] = page_token
    try:
        data = await _youtube_get("search", params)
    except HTTPException as exc:
        if exc.detail in {"quotaExceeded", "dailyLimitExceeded"}:
            raise HTTPException(status_code=429, detail="YouTube исчерпал дневную квоту поиска. Для её увеличения нужно одобрение Google.")
        raise
    items = []
    for result in data.get("items", []):
        video_id = result.get("id", {}).get("videoId")
        snippet = result.get("snippet", {})
        if not video_id:
            continue
        thumbs = snippet.get("thumbnails", {})
        thumbnail = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
        items.append({
            "videoId": video_id, "title": snippet.get("title", "Без названия"),
            "description": snippet.get("description", ""),
            "channelTitle": snippet.get("channelTitle", "Канал YouTube"),
            "channelId": snippet.get("channelId", ""),
            "publishedAt": snippet.get("publishedAt", ""),
            "thumbnail": thumbnail, "kind": "videos",
        })
    payload = {"items": items, "nextPageToken": data.get("nextPageToken"), "source": "YouTube",
               "personalized": True, "interest": chosen_topic, "remainingAppSearches": remaining}
    set_cache(cache_key, payload, max(settings.cache_ttl_seconds, 1800))
    return payload


@app.get("/api/videos")
async def video_details(ids: str = Query(min_length=11, max_length=600), user_id: str = Depends(current_user)) -> dict[str, Any]:
    id_list = [v for v in dict.fromkeys(ids.split(",")) if VIDEO_ID_RE.fullmatch(v)][:50]
    if not id_list:
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    cache_key = "videos::" + ",".join(sorted(id_list))
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    data = await _youtube_get("videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(id_list), "hl": "ru"})
    payload = {"items": [_video_row(r) for r in data.get("items", [])], "source": "YouTube"}
    set_cache(cache_key, payload, settings.cache_ttl_seconds)
    return payload


@app.get("/api/channels")
async def channel_details(ids: str = Query(min_length=24, max_length=1300), user_id: str = Depends(current_user)) -> dict[str, Any]:
    id_list = [v for v in dict.fromkeys(ids.split(",")) if CHANNEL_ID_RE.fullmatch(v)][:50]
    if not id_list:
        raise HTTPException(status_code=400, detail="Некорректный ID канала.")
    cache_key = "channels::" + ",".join(sorted(id_list))
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    data = await _youtube_get("channels", {"part": "snippet,statistics", "id": ",".join(id_list)})
    items = []
    for row in data.get("items", []):
        snippet = row.get("snippet", {})
        stats = row.get("statistics", {})
        thumbs = snippet.get("thumbnails", {})
        items.append({
            "channelId": row.get("id"),
            "title": snippet.get("title", "Канал"),
            "handle": snippet.get("customUrl", ""),
            "thumbnail": (thumbs.get("medium") or thumbs.get("default") or {}).get("url", ""),
            "subscriberCount": None if stats.get("hiddenSubscriberCount") else stats.get("subscriberCount"),
        })
    payload = {"items": items, "source": "YouTube"}
    set_cache(cache_key, payload, 3600)
    return payload


@app.get("/api/comments/{video_id}")
async def comments(
    video_id: str,
    page_token: str | None = Query(default=None, alias="pageToken", max_length=300),
    order: str = Query(default="relevance", pattern="^(relevance|time)$"),
    user_id: str = Depends(current_user),
) -> dict[str, Any]:
    if not VIDEO_ID_RE.fullmatch(video_id):
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    cache_key = f"comments::{video_id}::{order}::{page_token or 'first'}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    params: dict[str, Any] = {"part": "snippet", "videoId": video_id, "maxResults": 20,
                              "order": order, "textFormat": "plainText"}
    if page_token:
        params["pageToken"] = page_token
    try:
        data = await _youtube_get("commentThreads", params)
    except HTTPException as exc:
        if exc.detail in {"commentsDisabled", "videoNotFound", "forbidden"} or exc.status_code == 404:
            return {"items": [], "nextPageToken": None, "disabled": True, "source": "YouTube"}
        raise
    items = []
    for row in data.get("items", []):
        top = row.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
        items.append({
            "author": top.get("authorDisplayName", ""),
            "authorAvatar": top.get("authorProfileImageUrl", ""),
            "authorChannelUrl": top.get("authorChannelUrl", ""),
            "text": top.get("textDisplay", ""),
            "likeCount": top.get("likeCount", 0),
            "publishedAt": top.get("publishedAt", ""),
            "replyCount": row.get("snippet", {}).get("totalReplyCount", 0),
        })
    payload = {"items": items, "nextPageToken": data.get("nextPageToken"), "source": "YouTube"}
    set_cache(cache_key, payload, settings.cache_ttl_seconds)
    return payload
