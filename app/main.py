import re
import time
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
    reserve_youtube_api_call,
    set_cache,
    record_search_interest,
    save_recommendation_event,
    get_recommendation_signals,
    get_recently_exposed_video_ids,
    get_history_video_ids,
    set_video_reaction,
    get_video_reaction_summary,
    list_video_reactions,
    get_recommendation_cursor,
    set_recommendation_cursor,
    get_youtube_quota_status,
)
from .security import current_user
from .auth import router as auth_router
from .recommendations import build_profile, choose_topic, rank_candidates

BASE_DIR = __import__("pathlib").Path(__file__).resolve().parent
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
app = FastAPI(title="VideoHub API", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.include_router(auth_router)
POLICY_VERSION = "2026-12-10"


@app.middleware("http")
async def require_policy_acceptance(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.headers.get("X-VideoHub-Policy") != POLICY_VERSION:
        return JSONResponse({"detail": "Сначала прими Политику конфиденциальности VideoHub."}, status_code=428)
    response = await call_next(request)
    # Sliding renewal: keep a valid login alive across ordinary reloads and visits.
    # The token itself remains unchanged and HttpOnly; no credentials enter JS storage.
    cookie = request.cookies.get(settings.session_cookie, "")
    if cookie and request.url.path in {"/", "/api/account"}:
        try:
            from .security import token_hash
            from .db import renew_session
            new_expiry = time.time() + settings.session_days * 86400
            if renew_session(token_hash(cookie), new_expiry):
                response.set_cookie(
                    settings.session_cookie, cookie, max_age=settings.session_days * 86400,
                    httponly=True, secure=request.url.scheme == "https", samesite="lax", path="/",
                )
        except Exception:
            # Session renewal must never make an otherwise successful request fail.
            pass
    return response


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
    quota = get_youtube_quota_status(
        user_id,
        user_search_limit=settings.daily_search_limit,
        user_request_limit=settings.youtube_requests_per_user,
        project_search_limit=settings.youtube_project_search_limit,
        shared_units_limit=settings.youtube_daily_shared_units,
    )
    return {
        "ready": bool(settings.youtube_api_key),
        "searchLimit": settings.daily_search_limit,
        "requestsPerUser": settings.youtube_requests_per_user,
        "projectSearchLimit": settings.youtube_project_search_limit,
        "sharedUnitsLimit": settings.youtube_daily_shared_units,
        "quota": quota,
        "message": "Поиск подключён" if settings.youtube_api_key else "Добавь YOUTUBE_API_KEY в .env",
    }


def _published_after(window: str) -> str:
    """RFC 3339 timestamp for YouTube's publishedAfter filter."""
    from datetime import datetime, timedelta, timezone
    spans = {"hour": timedelta(hours=1), "today": timedelta(days=1),
             "week": timedelta(days=7), "month": timedelta(days=30), "year": timedelta(days=365)}
    return (datetime.now(timezone.utc) - spans[window]).strftime("%Y-%m-%dT%H:%M:%SZ")


@app.get("/api/search")
async def search_videos(
    q: str = Query(min_length=2, max_length=100),
    page_token: str | None = Query(default=None, alias="pageToken", max_length=300),
    kind: str = Query(default="videos", pattern="^(videos|shorts)$"),
    order: str = Query(default="relevance", pattern="^(relevance|date|viewCount|rating)$"),
    published: str = Query(default="any", pattern="^(any|hour|today|week|month|year)$"),
    duration: str = Query(default="any", pattern="^(any|short|medium|long)$"),
    live: str = Query(default="any", pattern="^(any|live)$"),
    channel_id: str | None = Query(default=None, alias="channelId", pattern="^UC[A-Za-z0-9_-]{22}$"),
    user_id: str = Depends(current_user),
) -> dict[str, Any]:
    if not settings.youtube_api_key:
        raise HTTPException(status_code=503, detail="Добавь YOUTUBE_API_KEY в файл .env, чтобы включить поиск.")

    clean_query = " ".join(q.split()).strip()
    if len(clean_query) < 2:
        raise HTTPException(status_code=400, detail="Введи хотя бы 2 символа.")
    if not page_token:
        record_search_interest(user_id, clean_query)

    # Cache only raw shared YouTube candidates. Never cache a user's ranked order
    # under a project-wide key: ranking is always performed separately per account.
    filters = f"{order}|{published}|{duration}|{live}|{channel_id or ''}"
    cache_key = f"search-candidates::{kind}::{clean_query.casefold()}::{filters}::{page_token or 'first'}"
    candidate_payload = get_cache(cache_key)
    cache_hit = candidate_payload is not None
    quota: dict[str, int] | None = None

    if candidate_payload is None:
        try:
            quota = reserve_search(
                user_id, clean_query, settings.daily_search_limit,
                settings.youtube_project_search_limit, settings.youtube_requests_per_user,
            )
        except ValueError as exc:
            raise HTTPException(status_code=429, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=429, detail=str(exc))

        params: dict[str, Any] = {
            "part": "snippet", "q": clean_query, "type": "video", "maxResults": 24,
            "safeSearch": "strict", "key": settings.youtube_api_key,
        }
        params["order"] = order
        if published != "any":
            params["publishedAfter"] = _published_after(published)
        if duration != "any" and kind != "shorts":
            params["videoDuration"] = duration
        if live == "live":
            params["eventType"] = "live"
        if channel_id:
            params["channelId"] = channel_id
        if kind == "shorts":
            # The API has no Shorts-only filter; this remains an approximation.
            params["videoDuration"] = "short"
            params["videoEmbeddable"] = "true"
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
                raise HTTPException(status_code=429, detail="YouTube исчерпал общую квоту поиска проекта. Лимит Google общий для всего приложения.")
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
                "videoId": video_id, "title": snippet.get("title", "Без названия"),
                "description": snippet.get("description", ""),
                "channelTitle": snippet.get("channelTitle", "Канал YouTube"),
                "channelId": snippet.get("channelId", ""),
                "categoryId": snippet.get("categoryId", ""),
                "publishedAt": snippet.get("publishedAt", ""),
                "thumbnail": thumbnail, "kind": kind,
            })
        candidate_payload = {"items": items, "nextPageToken": data.get("nextPageToken")}
        set_cache(cache_key, candidate_payload, max(settings.cache_ttl_seconds, 900))

    signals = get_recommendation_signals(user_id)
    ranked_items = rank_candidates(
        candidate_payload.get("items", []), signals,
        seen_ids=get_recently_exposed_video_ids(user_id, days=7),
        limit=24,
        seed=f"search:{user_id}:{time.time_ns()}:{clean_query.casefold()}:{page_token or 'first'}",
    )
    quota_status = get_youtube_quota_status(
        user_id,
        user_search_limit=settings.daily_search_limit,
        user_request_limit=settings.youtube_requests_per_user,
        project_search_limit=settings.youtube_project_search_limit,
        shared_units_limit=settings.youtube_daily_shared_units,
    )
    return {
        "items": ranked_items,
        "nextPageToken": candidate_payload.get("nextPageToken"),
        "cached": cache_hit,
        "remainingAppSearches": quota_status["remainingUserSearches"],
        "remainingUserRequests": quota_status["remainingUserRequests"],
        "remainingProjectSearches": quota_status["remainingProjectSearches"],
        "source": "YouTube · персональная сортировка VideoHub",
        "kind": kind,
        "notice": "Короткие ролики до 4 минут; не каждый результат обязательно является Shorts." if kind == "shorts" else None,
    }


class ReactionPayload(BaseModel):
    videoId: str = Field(min_length=11, max_length=11)
    rating: str = Field(pattern="^(like|dislike|none)$")
    video: dict[str, Any] = Field(default_factory=dict)


@app.get("/api/reactions")
async def get_reactions(ids: str = Query(min_length=11, max_length=600), user_id: str = Depends(current_user)) -> dict[str, Any]:
    ids_list = [value for value in dict.fromkeys(ids.split(",")) if VIDEO_ID_RE.fullmatch(value)][:50]
    if not ids_list:
        raise HTTPException(status_code=400, detail="Некорректные ID видео.")
    return {"items": get_video_reaction_summary(user_id, ids_list), "source": "VideoHub"}


@app.get("/api/reactions/liked")
async def liked_video_reactions(user_id: str = Depends(current_user)) -> dict[str, Any]:
    return {"items": list_video_reactions(user_id, "like", 200), "source": "VideoHub"}


@app.post("/api/reactions")
async def save_reaction(payload: ReactionPayload, user_id: str = Depends(current_user)) -> dict[str, Any]:
    if not VIDEO_ID_RE.fullmatch(payload.videoId):
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    raw = payload.video if isinstance(payload.video, dict) else {}
    item = {
        "videoId": payload.videoId,
        "title": str(raw.get("title") or "Видео")[:300],
        "description": str(raw.get("description") or "")[:1000],
        "channelTitle": str(raw.get("channelTitle") or "Канал YouTube")[:200],
        "channelId": str(raw.get("channelId") or "")[:30],
        "categoryId": str(raw.get("categoryId") or "")[:3],
        "publishedAt": str(raw.get("publishedAt") or "")[:40],
        "thumbnail": str(raw.get("thumbnail") or "")[:1000],
        "kind": raw.get("kind") if raw.get("kind") in {"videos", "shorts"} else "videos",
    }
    set_video_reaction(user_id, payload.videoId, payload.rating, item)
    event_type = {"like": "liked", "dislike": "disliked", "none": "rating_removed"}[payload.rating]
    save_recommendation_event(user_id, event_type, item)
    summary = get_video_reaction_summary(user_id, [payload.videoId]).get(
        payload.videoId, {"likes": 0, "dislikes": 0, "rating": "none"}
    )
    return {"ok": True, **summary, "source": "VideoHub"}


class VideoPayload(BaseModel):
    videoId: str = Field(min_length=11, max_length=11)
    title: str = Field(default="Видео", max_length=300)
    description: str = Field(default="", max_length=1000)
    channelTitle: str = Field(default="Канал YouTube", max_length=200)
    channelId: str = Field(default="", max_length=30)
    categoryId: str = Field(default="", max_length=3)
    publishedAt: str = Field(default="", max_length=40)
    thumbnail: str = Field(default="", max_length=1000)
    kind: str = Field(default="videos", pattern="^(videos|shorts)$")

    def checked(self) -> dict[str, Any]:
        data = self.model_dump()
        if not VIDEO_ID_RE.fullmatch(data["videoId"]):
            raise HTTPException(status_code=400, detail="Некорректный ID видео.")
        return data


class VideoEventPayload(BaseModel):
    eventType: str = Field(pattern="^(impression|open|watch_progress|completed|skipped|liked|disliked|not_interested|channel_not_interested)$")
    video: VideoPayload
    watchSeconds: float = Field(default=0, ge=0, le=86400)
    durationSeconds: float = Field(default=0, ge=0, le=86400)


@app.post("/api/events")
async def recommendation_event(payload: VideoEventPayload, user_id: str = Depends(current_user)) -> dict[str, bool]:
    save_recommendation_event(
        user_id, payload.eventType, payload.video.checked(), payload.watchSeconds, payload.durationSeconds,
    )
    return {"ok": True}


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


async def _youtube_get(endpoint: str, params: dict[str, Any], user_id: str) -> dict[str, Any]:
    if not settings.youtube_api_key:
        raise HTTPException(status_code=503, detail="Добавь YOUTUBE_API_KEY в файл .env.")
    try:
        reserve_youtube_api_call(user_id, f"{endpoint}.list", quota_cost=1)
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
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


def _duration_seconds(value: str) -> int:
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(value or ""))
    if not match:
        return 0
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def _video_row(row: dict[str, Any]) -> dict[str, Any]:
    snippet = row.get("snippet", {})
    stats = row.get("statistics", {})
    return {
        "videoId": row.get("id"),
        "title": snippet.get("title", "Без названия"),
        "description": snippet.get("description", ""),
        "channelTitle": snippet.get("channelTitle", "Канал YouTube"),
        "channelId": snippet.get("channelId", ""),
        "categoryId": snippet.get("categoryId", ""),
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
        data = await _youtube_get("videos", params, user_id)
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
    kind: str = Query(default="videos", pattern="^(videos|shorts)$"),
    user_id: str = Depends(current_user),
) -> dict[str, Any]:
    """Build a per-user feed from shared YouTube candidates and local behavior signals."""
    chosen_topic = " ".join((topic or "").split()).strip()
    if chosen_topic and not page_token:
        record_search_interest(user_id, chosen_topic)

    signals = get_recommendation_signals(user_id)
    profile = build_profile(signals)
    if not chosen_topic:
        chosen_topic = choose_topic(signals, profile, bucket=f"{user_id}:{int(time.time() // 3600)}")
    chosen_topic = chosen_topic[:100]
    cursor_scope = chosen_topic.casefold() if len(chosen_topic) >= 2 else "__trending__"
    # A per-account cursor moves to later YouTube pages on a fresh home visit.
    # An explicit pageToken from the UI takes precedence while loading more.
    effective_page_token = page_token or get_recommendation_cursor(user_id, cursor_scope)
    cursor_advance_allowed = False

    candidates: list[dict[str, Any]] = []
    next_page_token = None
    search_cached = False
    quota_notice = None
    candidate_payload = None
    # Exposure history is consulted before candidate discovery so a refresh can
    # automatically move to the next cached search pages when the first page is
    # mostly exhausted for this user.
    seen_ids = get_recently_exposed_video_ids(user_id, days=7)
    # A video already watched in the past is not a discovery candidate again.
    # This catches legacy history from before the recommendation-event system existed.
    watched_ids = get_history_video_ids(user_id)

    # Search candidates are cached without any user-specific ranking. This shares
    # expensive discovery results safely while each account receives its own ranking.
    if len(chosen_topic) >= 2 and settings.youtube_api_key:
        candidate_key = f"recommendation-candidates::{kind}::{chosen_topic.casefold()}::{effective_page_token or 'first'}"
        candidate_payload = get_cache(candidate_key)
        if candidate_payload is not None:
            search_cached = True
        else:
            try:
                quota = reserve_search(
                    user_id, chosen_topic, settings.daily_search_limit,
                    settings.youtube_project_search_limit, settings.youtube_requests_per_user,
                )
                params: dict[str, Any] = {
                    "part": "snippet", "q": chosen_topic, "type": "video", "maxResults": 24,
                    "safeSearch": "strict", "order": "relevance",
                }
                if kind == "shorts":
                    params["videoDuration"] = "short"
                if effective_page_token:
                    params["pageToken"] = effective_page_token
                async with httpx.AsyncClient(timeout=18) as client:
                    response = await client.get("https://www.googleapis.com/youtube/v3/search", params={
                        **params, "key": settings.youtube_api_key,
                    })
                data = response.json()
                if response.is_error or "error" in data:
                    reason = ""
                    try:
                        reason = data["error"]["errors"][0].get("reason", "")
                    except (KeyError, IndexError, TypeError):
                        pass
                    if reason in {"quotaExceeded", "dailyLimitExceeded"}:
                        quota_notice = "YouTube исчерпал общую квоту поиска проекта. Пока показываем доступные рекомендации из кэша и подписок."
                    else:
                        detail = data.get("error", {}).get("message", "Ошибка YouTube Data API")
                        raise HTTPException(status_code=502, detail=f"YouTube API: {detail}")
                else:
                    items = []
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
                            "categoryId": snippet.get("categoryId", ""),
                            "publishedAt": snippet.get("publishedAt", ""),
                            "thumbnail": thumbnail,
                            "kind": "videos",
                        })
                    candidate_payload = {"items": items, "nextPageToken": data.get("nextPageToken")}
                    set_cache(candidate_key, candidate_payload, max(settings.cache_ttl_seconds, 900))
            except ValueError as exc:
                raise HTTPException(status_code=429, detail=str(exc))
            except RuntimeError as exc:
                quota_notice = str(exc)
            except (httpx.RequestError, ValueError):
                quota_notice = "Не удалось обновить поиск YouTube; используем доступные источники."
        if candidate_payload:
            cursor_advance_allowed = True
            candidates.extend(candidate_payload.get("items", []))
            next_page_token = candidate_payload.get("nextPageToken")

            # Refresh rotation: if most first-page results were already shown,
            # add cached next pages until there are enough fresh candidates.
            # At most three search pages are considered per homepage load.
            page_payload = candidate_payload
            page_count = 1
            while (not page_token and page_count < 3 and page_payload.get("nextPageToken")
                   and len({str(x.get("videoId")) for x in candidates if x.get("videoId") and str(x.get("videoId")) not in seen_ids}) < 18):
                following_token = str(page_payload["nextPageToken"])
                page_key = f"recommendation-candidates::{kind}::{chosen_topic.casefold()}::{following_token}"
                following_payload = get_cache(page_key)
                if following_payload is None:
                    try:
                        reserve_search(
                            user_id, chosen_topic, settings.daily_search_limit,
                            settings.youtube_project_search_limit, settings.youtube_requests_per_user,
                        )
                    except (ValueError, RuntimeError) as exc:
                        quota_notice = quota_notice or str(exc)
                        break
                    page_params = {
                        "part": "snippet", "q": chosen_topic, "type": "video", "maxResults": 24,
                        "safeSearch": "strict", "order": "relevance", "pageToken": following_token,
                    }
                    if kind == "shorts":
                        page_params["videoDuration"] = "short"
                    try:
                        async with httpx.AsyncClient(timeout=18) as client:
                            page_response = await client.get(
                                "https://www.googleapis.com/youtube/v3/search",
                                params={**page_params, "key": settings.youtube_api_key},
                            )
                        page_data = page_response.json()
                    except (httpx.RequestError, ValueError):
                        quota_notice = quota_notice or "Не удалось загрузить следующую подборку YouTube."
                        break
                    if page_response.is_error or "error" in page_data:
                        quota_notice = quota_notice or "YouTube не дал следующую страницу результатов."
                        break
                    page_items = []
                    for result in page_data.get("items", []):
                        video_id = result.get("id", {}).get("videoId")
                        snippet = result.get("snippet", {})
                        if not video_id:
                            continue
                        thumbs = snippet.get("thumbnails", {})
                        thumbnail = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
                        page_items.append({
                            "videoId": video_id, "title": snippet.get("title", "Без названия"),
                            "description": snippet.get("description", ""),
                            "channelTitle": snippet.get("channelTitle", "Канал YouTube"),
                            "channelId": snippet.get("channelId", ""),
                            "categoryId": snippet.get("categoryId", ""),
                            "publishedAt": snippet.get("publishedAt", ""),
                            "thumbnail": thumbnail, "kind": "videos",
                        })
                    following_payload = {"items": page_items, "nextPageToken": page_data.get("nextPageToken")}
                    set_cache(page_key, following_payload, max(settings.cache_ttl_seconds, 900))
                candidates.extend(following_payload.get("items", []))
                page_payload = following_payload
                next_page_token = page_payload.get("nextPageToken")
                page_count += 1

    # A shared trending shelf adds exploration candidates. For cold-start users,
    # keep a private pagination cursor so every home refresh advances to new pages.
    try:
        trending_start_token = effective_page_token if not chosen_topic else None
        trending_payload = await trending(category=None, page_token=trending_start_token, user_id=user_id)
        candidates.extend(trending_payload.get("items", []))
        if not chosen_topic:
            cursor_advance_allowed = True
            next_page_token = trending_payload.get("nextPageToken")
            page_payload = trending_payload
            page_count = 1
            fresh_count = len({str(x.get("videoId")) for x in candidates
                               if x.get("videoId") and str(x.get("videoId")) not in seen_ids})
            while (not page_token and page_count < 3 and page_payload.get("nextPageToken") and fresh_count < 18):
                try:
                    more_trending = await trending(
                        category=None, page_token=page_payload["nextPageToken"], user_id=user_id
                    )
                except HTTPException as exc:
                    quota_notice = quota_notice or str(exc.detail)
                    break
                candidates.extend(more_trending.get("items", []))
                page_payload = more_trending
                next_page_token = page_payload.get("nextPageToken")
                fresh_count = len({str(x.get("videoId")) for x in candidates
                                   if x.get("videoId") and str(x.get("videoId")) not in seen_ids})
                page_count += 1
    except HTTPException as exc:
        quota_notice = quota_notice or str(exc.detail)

    # Cheap discovery (videos.list, 1 quota unit per page, shared cache): the popular
    # chart for the user's strongest categories. Each category keeps its own per-user
    # cursor, so repeated visits move through the chart instead of replaying page one.
    if not page_token:
        for category_id, _weight in profile["positiveCategories"].most_common(2):
            scope = f"popular-{category_id}"
            try:
                popular = await trending(category=category_id, page_token=get_recommendation_cursor(user_id, scope),
                                         user_id=user_id)
            except HTTPException as exc:
                quota_notice = quota_notice or str(exc.detail)
                continue
            candidates.extend(popular.get("items", []))
            set_recommendation_cursor(user_id, scope, popular.get("nextPageToken"))

    if cursor_advance_allowed:
        set_recommendation_cursor(user_id, cursor_scope, next_page_token)

    # Include recent uploads from a small rotating sample of the user's subscribed
    # channels. Public playlist results are cached per channel and shared safely.
    # Subscriptions plus channels the user liked. Rotated every 15 minutes so new uploads
    # keep arriving without a search call per user.
    subscription_rows = list(signals.get("subscriptions", []))
    liked_channel_rows = [{"channel_id": cid} for cid, _w in profile["likedChannels"].most_common(8) if cid]
    channel_pool = subscription_rows + liked_channel_rows
    if channel_pool:
        import random as _random
        sample_seed = f"{user_id}:{int(time.time() // 900)}"
        sample_rng = _random.Random(sample_seed)
        chosen_subs = list(channel_pool)
        sample_rng.shuffle(chosen_subs)
        chosen_subs = chosen_subs[:4]
        channel_ids = [str(row.get("channel_id")) for row in chosen_subs if row.get("channel_id")]
        uploads_map: dict[str, str] = {}
        missing_channels = []
        for channel_id in channel_ids:
            cached_uploads = get_cache(f"uploads-playlist::{channel_id}")
            if cached_uploads and cached_uploads.get("playlistId"):
                uploads_map[channel_id] = cached_uploads["playlistId"]
            else:
                missing_channels.append(channel_id)
        if missing_channels:
            try:
                channel_data = await _youtube_get(
                    "channels", {"part": "contentDetails", "id": ",".join(missing_channels)}, user_id
                )
                for row in channel_data.get("items", []):
                    channel_id = row.get("id")
                    playlist_id = row.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
                    if channel_id and playlist_id:
                        uploads_map[channel_id] = playlist_id
                        set_cache(f"uploads-playlist::{channel_id}", {"playlistId": playlist_id}, 86400)
            except HTTPException as exc:
                quota_notice = quota_notice or str(exc.detail)
        for channel_id, playlist_id in uploads_map.items():
            upload_key = f"subscription-uploads::{playlist_id}"
            upload_payload = get_cache(upload_key)
            if upload_payload is None:
                try:
                    upload_payload = await _youtube_get("playlistItems", {
                        "part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": 10,
                    }, user_id)
                    set_cache(upload_key, upload_payload, 900)
                except HTTPException as exc:
                    quota_notice = quota_notice or str(exc.detail)
                    continue
            for row in upload_payload.get("items", []):
                snippet = row.get("snippet", {})
                video_id = row.get("contentDetails", {}).get("videoId") or snippet.get("resourceId", {}).get("videoId")
                if not video_id:
                    continue
                thumbs = snippet.get("thumbnails", {})
                thumbnail = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
                candidates.append({
                    "videoId": video_id, "title": snippet.get("title", "Видео"),
                    "description": snippet.get("description", ""),
                    "channelTitle": snippet.get("channelTitle", "Канал YouTube"),
                    "channelId": snippet.get("channelId", channel_id),
                    "publishedAt": snippet.get("publishedAt", ""), "thumbnail": thumbnail, "kind": "videos",
                })

    # Enrich candidates in one batched videos.list call (50 IDs max), then rank
    # locally. The metadata cache makes this cheap on repeated opens.
    unique_ids = list(dict.fromkeys(str(item.get("videoId")) for item in candidates if item.get("videoId")))[:50]
    if unique_ids:
        video_key = "recommendation-video-details::" + ",".join(sorted(unique_ids))
        detail_payload = get_cache(video_key)
        if detail_payload is None:
            try:
                detail_payload = await _youtube_get("videos", {
                    "part": "snippet,statistics,contentDetails", "id": ",".join(unique_ids), "hl": "ru",
                }, user_id)
                detail_payload = {"items": [_video_row(row) for row in detail_payload.get("items", [])]}
                set_cache(video_key, detail_payload, 1800)
            except HTTPException as exc:
                quota_notice = quota_notice or str(exc.detail)
        if detail_payload:
            detail_map = {item.get("videoId"): item for item in detail_payload.get("items", [])}
            candidates = [{**item, **{k: v for k, v in detail_map.get(item.get("videoId"), {}).items() if v not in (None, "")}}
                          for item in candidates]

    if kind == "shorts":
        candidates = [c for c in candidates if 0 < _duration_seconds(str(c.get("duration") or "")) <= 180]

    ignored_channels = profile.get("ignoredChannels", set())
    # Videos shown in the last two days are suppressed while the pool is healthy, so a
    # reload shows new items instead of the same first page.
    recent_ids = get_recently_exposed_video_ids(user_id, days=2)
    available_fresh = {
        str(item.get("videoId")) for item in candidates
        if item.get("videoId")
        and str(item.get("videoId")) not in watched_ids | recent_ids
        and str(item.get("channelId") or "") not in ignored_channels
    }
    # If we have a healthy pool, avoid showing any card already surfaced in the
    # recent week. When the pool is thin, keep seen items as a low-score fallback.
    suppress_recent = recent_ids if len(available_fresh) >= 8 else set()
    ranked = rank_candidates(
        candidates, signals, seen_ids=seen_ids, limit=24,
        seed=f"{user_id}:{time.time_ns()}:{chosen_topic}",
        exclude_ids=watched_ids | suppress_recent,
    )
    for item in ranked:
        save_recommendation_event(user_id, "impression", item)

    return {
        "items": ranked,
        "nextPageToken": next_page_token,
        "source": "VideoHub personalized ranking",
        "kind": kind,
        "personalized": bool(profile["hasSignals"]),
        "interest": chosen_topic or None,
        "cachedCandidates": search_cached,
        "notice": quota_notice,
    }


@app.get("/api/videos")
async def video_details(ids: str = Query(min_length=11, max_length=600), user_id: str = Depends(current_user)) -> dict[str, Any]:
    id_list = [v for v in dict.fromkeys(ids.split(",")) if VIDEO_ID_RE.fullmatch(v)][:50]
    if not id_list:
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    cache_key = "videos::" + ",".join(sorted(id_list))
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    data = await _youtube_get("videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(id_list), "hl": "ru"}, user_id)
    payload = {"items": [_video_row(r) for r in data.get("items", [])], "source": "YouTube"}
    set_cache(cache_key, payload, settings.cache_ttl_seconds)
    return payload


@app.get("/api/channel/{channel_id}")
async def channel_page_data(
    channel_id: str,
    tab: str = Query(default="videos", pattern="^(videos|shorts|playlists)$"),
    page_token: str | None = Query(default=None, alias="pageToken", max_length=300),
    user_id: str = Depends(current_user),
) -> dict[str, Any]:
    """Public channel profile and uploads, with shared cache and per-user quota accounting."""
    if not CHANNEL_ID_RE.fullmatch(channel_id):
        raise HTTPException(status_code=400, detail="Некорректный ID канала.")
    profile_key = f"channel-profile-v2::{channel_id}"
    profile = get_cache(profile_key)
    if profile is None:
        data = await _youtube_get("channels", {
            "part": "snippet,statistics,contentDetails", "id": channel_id,
        }, user_id)
        rows = data.get("items", [])
        if not rows:
            raise HTTPException(status_code=404, detail="Канал не найден или его данные недоступны.")
        row = rows[0]
        snippet = row.get("snippet", {})
        stats = row.get("statistics", {})
        thumbnails = snippet.get("thumbnails", {})
        profile = {
            "channelId": row.get("id"),
            "title": snippet.get("title", "Канал YouTube"),
            "description": snippet.get("description", ""),
            "handle": snippet.get("customUrl", ""),
            "thumbnail": (thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default") or {}).get("url", ""),
            "subscriberCount": None if stats.get("hiddenSubscriberCount") else stats.get("subscriberCount"),
            "uploadsPlaylistId": row.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads"),
        }
        set_cache(profile_key, profile, 3600)

    if tab == "playlists":
        cache_key = f"channel-playlists-v1::{channel_id}::{page_token or 'first'}"
        cached = get_cache(cache_key)
        if cached is not None:
            return {"channel": profile, **cached, "tab": tab}
        params: dict[str, Any] = {"part": "snippet,contentDetails", "channelId": channel_id, "maxResults": 24}
        if page_token:
            params["pageToken"] = page_token
        data = await _youtube_get("playlists", params, user_id)
        items = []
        for row in data.get("items", []):
            snippet = row.get("snippet", {})
            thumbs = snippet.get("thumbnails", {})
            thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
            items.append({
                "playlistId": row.get("id"),
                "title": snippet.get("title", "Плейлист"),
                "description": snippet.get("description", ""),
                "thumbnail": thumb,
                "itemCount": row.get("contentDetails", {}).get("itemCount", 0),
                "channelTitle": profile.get("title", "Канал YouTube"),
            })
        payload = {"items": items, "nextPageToken": data.get("nextPageToken")}
        set_cache(cache_key, payload, 900)
        return {"channel": profile, **payload, "tab": tab}

    playlist_id = profile.get("uploadsPlaylistId")
    if not playlist_id:
        return {"channel": profile, "items": [], "nextPageToken": None, "tab": tab}
    videos_key = f"channel-uploads-v4::{tab}::{playlist_id}::{page_token or 'first'}"
    cached = get_cache(videos_key)
    if cached is not None:
        return {"channel": profile, **cached, "tab": tab}
    params: dict[str, Any] = {"part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": 30}
    if page_token:
        params["pageToken"] = page_token
    data = await _youtube_get("playlistItems", params, user_id)
    raw_items = []
    for row in data.get("items", []):
        snippet = row.get("snippet", {})
        content = row.get("contentDetails", {})
        video_id = content.get("videoId") or snippet.get("resourceId", {}).get("videoId")
        if not video_id or snippet.get("title") in {"Private video", "Deleted video"}:
            continue
        thumbs = snippet.get("thumbnails", {})
        thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
        raw_items.append({
            "videoId": video_id, "title": snippet.get("title", "Видео"),
            "description": snippet.get("description", ""),
            "channelTitle": profile.get("title", "Канал YouTube"),
            "channelId": channel_id,
            "publishedAt": content.get("videoPublishedAt") or snippet.get("publishedAt", ""),
            "thumbnail": thumb, "kind": "shorts" if tab == "shorts" else "videos",
        })

    if raw_items:
        ids = [item["videoId"] for item in raw_items][:50]
        details = await _youtube_get("videos", {
            "part": "snippet,contentDetails,statistics", "id": ",".join(ids), "hl": "ru",
        }, user_id)
        detail_map = {str(row.get("id")): row for row in details.get("items", [])}
        # The YouTube Data API does not expose a definitive Shorts flag or
        # aspect ratio. Keep the channel tabs distinct using the current <=180s
        # Shorts length limit as a transparent approximation.
        separated_items = []
        for item in raw_items:
            row = detail_map.get(item["videoId"])
            if not row:
                continue
            seconds = _duration_seconds(row.get("contentDetails", {}).get("duration", ""))
            if tab == "shorts" and 0 < seconds <= 180:
                separated_items.append(_video_row(row) | {"kind": "shorts"})
            elif tab == "videos" and seconds > 180:
                separated_items.append(_video_row(row) | {"kind": "videos"})
        raw_items = separated_items

    payload = {"items": raw_items, "nextPageToken": data.get("nextPageToken"),
               "notice": "VideoHub разделяет Видео и Shorts приблизительно по длительности: ролики до 3 минут попадают в Shorts. YouTube Data API не отдаёт отдельный признак Shorts или ориентацию кадра." if tab in {"shorts", "videos"} else None}
    set_cache(videos_key, payload, 900)
    return {"channel": profile, **payload, "tab": tab}


@app.get("/api/public/playlist/{playlist_id}")
async def public_playlist_items(
    playlist_id: str,
    page_token: str | None = Query(default=None, alias="pageToken", max_length=300),
    user_id: str = Depends(current_user),
) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,64}", playlist_id):
        raise HTTPException(status_code=400, detail="Некорректный ID плейлиста.")
    cache_key = f"public-playlist-v1::{playlist_id}::{page_token or 'first'}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    params: dict[str, Any] = {"part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": 24}
    if page_token:
        params["pageToken"] = page_token
    data = await _youtube_get("playlistItems", params, user_id)
    items = []
    for row in data.get("items", []):
        snippet = row.get("snippet", {})
        content = row.get("contentDetails", {})
        video_id = content.get("videoId") or snippet.get("resourceId", {}).get("videoId")
        if not video_id or snippet.get("title") in {"Private video", "Deleted video"}:
            continue
        thumbs = snippet.get("thumbnails", {})
        thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
        items.append({
            "videoId": video_id, "title": snippet.get("title", "Видео"),
            "description": snippet.get("description", ""),
            "channelTitle": snippet.get("videoOwnerChannelTitle") or snippet.get("channelTitle", "YouTube"),
            "channelId": snippet.get("videoOwnerChannelId") or "",
            "publishedAt": content.get("videoPublishedAt") or snippet.get("publishedAt", ""),
            "thumbnail": thumb,
        })
    payload = {"items": items, "nextPageToken": data.get("nextPageToken"), "source": "YouTube"}
    set_cache(cache_key, payload, 900)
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
    data = await _youtube_get("channels", {"part": "snippet,statistics", "id": ",".join(id_list)}, user_id)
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
        data = await _youtube_get("commentThreads", params, user_id)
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
