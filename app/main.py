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
    set_cache,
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
        "maxResults": 10,
        "safeSearch": "strict",
        "regionCode": "UZ",
        "relevanceLanguage": "ru",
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
            "publishedAt": snippet.get("publishedAt", ""),
            "thumbnail": thumbnail,
            "kind": kind,
        })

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
