import base64
import json
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from .config import settings
from .db import (
    consume_oauth_state, create_account, get_account, get_oauth_account,
    save_oauth_account, update_account_profile, merge_user_data, get_cache, set_cache,
)
from .security import create_login_session, hash_password, token_hash

router = APIRouter()
USERNAME_RE = __import__("re").compile(r"^[A-Za-z0-9_.-]{3,24}$")


def _fernet() -> Fernet:
    if not settings.token_encryption_key:
        raise HTTPException(status_code=503, detail="Для OAuth добавь TOKEN_ENCRYPTION_KEY в .env. Подробности — в README.")
    try:
        return Fernet(settings.token_encryption_key.encode("ascii"))
    except (ValueError, TypeError):
        raise HTTPException(status_code=503, detail="TOKEN_ENCRYPTION_KEY имеет неправильный формат. Создай новый ключ по инструкции README.")


def encrypt_token(value: str | None) -> str | None:
    if not value:
        return None
    return _fernet().encrypt(value.encode()).decode()


def decrypt_token(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _fernet().decrypt(value.encode()).decode()
    except (InvalidToken, ValueError):
        raise HTTPException(status_code=503, detail="Не удалось расшифровать OAuth-токен. Проверь TOKEN_ENCRYPTION_KEY на сервере.")


def _set_session(response: RedirectResponse, request: Request, account_id: str) -> None:
    token, expires = create_login_session(account_id)
    response.set_cookie(
        settings.session_cookie, token, max_age=max(1, int(expires - time.time())),
        httponly=True, secure=request.url.scheme == "https", samesite="lax", path="/",
    )


def _account_for_oauth(provider: str, subject: str, email: str | None, display_name: str | None,
                       link_account_id: str | None, source_user_id: str | None,
                       avatar_url: str | None = None) -> str:
    existing = get_oauth_account(provider, subject)
    if existing:
        account_id = str(existing["account_id"])
        if link_account_id and account_id != link_account_id:
            raise HTTPException(status_code=409, detail="Этот аккаунт провайдера уже привязан к другому VideoHub-аккаунту.")
    elif link_account_id:
        account_id = link_account_id
    else:
        import uuid
        account_id = "acct_" + uuid.uuid4().hex
        base = (email.split("@")[0] if email else f"{provider}_{subject[-8:]}")
        clean = __import__("re").sub(r"[^A-Za-z0-9_.-]", "_", base)[:18] or f"{provider}user"
        username = clean
        suffix = 1
        while True:
            from .db import get_account_by_username
            if not get_account_by_username(username.casefold()):
                break
            suffix += 1
            username = f"{clean[:18]}{suffix}"
        create_account(account_id, username, username.casefold(), None, email, display_name)
    # Only keep a verified HTTPS profile image returned by Google's userinfo endpoint.
    safe_avatar = avatar_url if isinstance(avatar_url, str) and avatar_url.startswith("https://") else None
    update_account_profile(account_id, email, display_name, safe_avatar)
    if source_user_id:
        merge_user_data(source_user_id, account_id)
    return account_id


@router.post("/api/auth/register")
async def register(payload: dict[str, Any], request: Request):
    from .db import create_account, get_account_by_username
    from .security import current_user
    username = str(payload.get("username", "")).strip()
    password = str(payload.get("password", ""))
    if not USERNAME_RE.fullmatch(username):
        raise HTTPException(status_code=400, detail="Юзернейм: 3–24 символа, только латиница, цифры, точка, дефис и _.")
    if len(password) < 10 or len(password) > 128:
        raise HTTPException(status_code=400, detail="Пароль должен содержать от 10 до 128 символов.")
    normalized = username.casefold()
    if get_account_by_username(normalized):
        raise HTTPException(status_code=409, detail="Такой юзернейм уже занят.")
    import uuid
    account_id = "acct_" + uuid.uuid4().hex
    create_account(account_id, username, normalized, hash_password(password), display_name=username)
    source_id = current_user(request)
    merge_user_data(source_id, account_id)
    response = {"ok": True, "account": {"id": account_id, "username": username}}
    from fastapi.responses import JSONResponse
    result = JSONResponse(response)
    _set_session(result, request, account_id)
    return result


@router.post("/api/auth/login")
async def login(payload: dict[str, Any], request: Request):
    from .db import get_account_by_username, merge_user_data
    from .security import verify_password, current_user
    username = str(payload.get("username", "")).strip().casefold()
    password = str(payload.get("password", ""))
    account = get_account_by_username(username)
    if not account or not verify_password(password, account.get("password_hash")):
        raise HTTPException(status_code=401, detail="Неверный юзернейм или пароль.")
    account_id = str(account["id"])
    merge_user_data(current_user(request), account_id)
    from fastapi.responses import JSONResponse
    result = JSONResponse({"ok": True, "account": {"id": account_id, "username": account["username"]}})
    _set_session(result, request, account_id)
    return result


@router.post("/api/auth/logout")
async def logout(request: Request):
    from .db import delete_session
    cookie = request.cookies.get(settings.session_cookie, "")
    if cookie:
        delete_session(token_hash(cookie))
    from fastapi.responses import JSONResponse
    response = JSONResponse({"ok": True})
    response.delete_cookie(settings.session_cookie, path="/")
    return response


@router.get("/api/account")
async def account_info(request: Request):
    from .security import optional_account
    from .db import list_account_connections
    account_id = optional_account(request)
    if not account_id:
        return {"authenticated": False, "account": None, "connections": []}
    account = get_account(account_id)
    return {"authenticated": bool(account), "account": account, "connections": list_account_connections(account_id)}


async def _start_oauth(provider: str, request: Request, handoff: bool = False):
    from .security import current_user, optional_account
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    account_id = optional_account(request)
    source_user = current_user(request)
    # Store only identifiers and a nonce; no credentials are placed in the browser URL except state.
    from .db import save_oauth_state
    save_oauth_state(state, provider, nonce, account_id, source_user)
    if provider == "google":
        _fernet()  # verify that Google tokens can be encrypted before redirecting the user
        missing = [key for key, value in (("GOOGLE_CLIENT_ID", settings.google_client_id),
                                           ("GOOGLE_CLIENT_SECRET", settings.google_client_secret),
                                           ("GOOGLE_REDIRECT_URI", settings.google_redirect_uri)) if not value]
        if missing:
            raise HTTPException(status_code=503, detail="Google OAuth ещё не настроен на сервере: " + ", ".join(missing))
        params = {
            "client_id": settings.google_client_id,
            "redirect_uri": settings.google_redirect_uri,
            "response_type": "code",
            "scope": "openid email profile https://www.googleapis.com/auth/youtube.readonly",
            "state": state,
            "nonce": nonce,
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent select_account",
        }
        if handoff and source_user:
            from .db import create_handoff
            create_handoff(state, source_user)
        return {"authUrl": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params), "state": state}
    missing = [key for key, value in (("APPLE_CLIENT_ID", settings.apple_client_id),
                                       ("APPLE_TEAM_ID", settings.apple_team_id),
                                       ("APPLE_KEY_ID", settings.apple_key_id),
                                       ("APPLE_PRIVATE_KEY_PATH", settings.apple_private_key_path),
                                       ("APPLE_REDIRECT_URI", settings.apple_redirect_uri)) if not value]
    if missing:
        raise HTTPException(status_code=503, detail="Apple Sign-In ещё не настроен на сервере: " + ", ".join(missing))
    params = {
        "client_id": settings.apple_client_id,
        "redirect_uri": settings.apple_redirect_uri,
        "response_type": "code",
        "response_mode": "form_post",
        "scope": "name email",
        "state": state,
        "nonce": nonce,
    }
    if handoff and source_user:
        from .db import create_handoff
        create_handoff(state, source_user)
    return {"authUrl": "https://appleid.apple.com/auth/authorize?" + urlencode(params), "state": state}


async def _wants_handoff(request: Request) -> bool:
    try:
        body = await request.json()
        return bool(body.get("handoff")) if isinstance(body, dict) else False
    except Exception:
        return False


@router.post("/api/auth/google/start")
async def google_start(request: Request):
    return await _start_oauth("google", request, await _wants_handoff(request))


@router.post("/api/auth/apple/start")
async def apple_start(request: Request):
    return await _start_oauth("apple", request, await _wants_handoff(request))


HANDOFF_PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VideoHub — вход выполнен</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f0f11;color:#f4f4f5;font:16px/1.5 system-ui,sans-serif;text-align:center;padding:24px}
img{width:96px;height:96px;border-radius:22px}h1{font-size:22px;margin:16px 0 8px}p{color:#aaaab2;margin:0}</style></head>
<body><div><img src="/static/icon-192.png" alt=""><h1>Вход выполнен</h1><p>Вернись в Telegram — VideoHub подхватит аккаунт автоматически.<br>Эту вкладку можно закрыть.</p></div></body></html>"""


def _finish(request: Request, state: str, account_id: str):
    from .db import complete_handoff
    from fastapi.responses import HTMLResponse
    if complete_handoff(state, account_id):
        response = HTMLResponse(HANDOFF_PAGE)
    else:
        response = RedirectResponse("/", status_code=303)
    _set_session(response, request, account_id)
    return response


@router.get("/api/auth/handoff/{state}")
async def handoff_status(state: str, request: Request):
    """Polled by the Mini App while the user signs in in the external browser."""
    from .security import current_user
    from .db import take_handoff
    from fastapi.responses import JSONResponse
    if len(state) > 100:
        raise HTTPException(status_code=400, detail="Некорректный запрос.")
    exists, account_id = take_handoff(state, current_user(request))
    if not exists:
        return JSONResponse({"status": "expired"})
    if not account_id:
        return JSONResponse({"status": "pending"})
    response = JSONResponse({"status": "done"})
    _set_session(response, request, account_id)
    return response


async def _google_callback(code: str, state: str, request: Request):
    from .db import consume_oauth_state
    saved = consume_oauth_state(state, "google")
    if not saved:
        raise HTTPException(status_code=400, detail="Сеанс входа истёк. Вернись в приложение и попробуй снова.")
    async with httpx.AsyncClient(timeout=20) as client:
        token_response = await client.post("https://oauth2.googleapis.com/token", data={
            "code": code, "client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
            "redirect_uri": settings.google_redirect_uri, "grant_type": "authorization_code",
        })
        token_data = token_response.json()
        if token_response.is_error or "access_token" not in token_data or not token_data.get("id_token"):
            raise HTTPException(status_code=400, detail="Google не завершил авторизацию. Проверь OAuth-настройки и redirect URI.")
        try:
            jwks = jwt.PyJWKClient("https://www.googleapis.com/oauth2/v3/certs")
            signing_key = jwks.get_signing_key_from_jwt(token_data["id_token"])
            claims = jwt.decode(token_data["id_token"], signing_key.key, algorithms=["RS256"],
                                audience=settings.google_client_id,
                                issuer=["https://accounts.google.com", "accounts.google.com"])
        except Exception:
            raise HTTPException(status_code=401, detail="Не удалось проверить Google ID-токен.")
        if claims.get("nonce") != saved.get("nonce") or not claims.get("sub"):
            raise HTTPException(status_code=401, detail="Проверка Google nonce не прошла.")
        info_response = await client.get("https://openidconnect.googleapis.com/v1/userinfo",
                                         headers={"Authorization": f"Bearer {token_data['access_token']}"})
        info = info_response.json()
    if info_response.is_error or not info.get("sub"):
        raise HTTPException(status_code=400, detail="Google не вернул подтверждённый профиль.")
    account_id = _account_for_oauth("google", str(info["sub"]), info.get("email"), info.get("name"),
                                   saved.get("account_id"), saved.get("source_user_id"), info.get("picture"))
    save_oauth_account("google", str(info["sub"]), account_id, info.get("email"), info.get("name"),
                       encrypt_token(token_data.get("access_token")), encrypt_token(token_data.get("refresh_token")),
                       time.time() + int(token_data.get("expires_in", 3600)))
    return _finish(request, state, account_id)


@router.get("/auth/google/callback")
async def google_callback(code: str, state: str, request: Request):
    return await _google_callback(code, state, request)


def _apple_client_secret() -> str:
    try:
        private_key = Path(settings.apple_private_key_path).read_text(encoding="utf-8")
    except OSError:
        raise HTTPException(status_code=503, detail="Не найден APPLE_PRIVATE_KEY_PATH.")
    now = int(time.time())
    return jwt.encode({"iss": settings.apple_team_id, "iat": now, "exp": now + 300 * 24 * 3600,
                       "aud": "https://appleid.apple.com", "sub": settings.apple_client_id},
                      private_key, algorithm="ES256", headers={"kid": settings.apple_key_id})


async def _apple_callback(request: Request):
    form = await request.form()
    state = str(form.get("state", ""))
    code = str(form.get("code", ""))
    saved = consume_oauth_state(state, "apple")
    if not saved or not code:
        raise HTTPException(status_code=400, detail="Сеанс Apple-входа истёк. Попробуй снова.")
    async with httpx.AsyncClient(timeout=20) as client:
        token_response = await client.post("https://appleid.apple.com/auth/token", data={
            "client_id": settings.apple_client_id, "client_secret": _apple_client_secret(),
            "code": code, "grant_type": "authorization_code", "redirect_uri": settings.apple_redirect_uri,
        })
        data = token_response.json()
    if token_response.is_error or not data.get("id_token"):
        raise HTTPException(status_code=400, detail="Apple не завершил авторизацию. Проверь настройки Sign in with Apple.")
    try:
        jwks = jwt.PyJWKClient("https://appleid.apple.com/auth/keys")
        signing_key = jwks.get_signing_key_from_jwt(data["id_token"])
        claims = jwt.decode(data["id_token"], signing_key.key, algorithms=["RS256"],
                            audience=settings.apple_client_id, issuer="https://appleid.apple.com")
    except Exception:
        raise HTTPException(status_code=401, detail="Не удалось проверить подпись Apple ID-токена.")
    if claims.get("nonce") != saved.get("nonce") or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Проверка Apple nonce не прошла.")
    email = claims.get("email")
    account_id = _account_for_oauth("apple", str(claims["sub"]), email, email,
                                   saved.get("account_id"), saved.get("source_user_id"))
    save_oauth_account("apple", str(claims["sub"]), account_id, email, email)
    return _finish(request, state, account_id)


@router.post("/auth/apple/callback")
async def apple_callback(request: Request):
    return await _apple_callback(request)


async def google_access_token(account_id: str) -> tuple[str, dict[str, Any]]:
    from .db import get_account_oauth
    linked = get_account_oauth(account_id, "google")
    if not linked:
        raise HTTPException(status_code=400, detail="Сначала подключи Google-аккаунт с доступом к YouTube.")
    access_token = decrypt_token(linked.get("access_token_enc"))
    expiry = float(linked.get("token_expires_at") or 0)
    if access_token and expiry > time.time() + 60:
        return access_token, linked
    refresh_token = decrypt_token(linked.get("refresh_token_enc"))
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Google-токен истёк. Нажми «Подключить Google / YouTube» ещё раз.")
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post("https://oauth2.googleapis.com/token", data={
            "client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
            "refresh_token": refresh_token, "grant_type": "refresh_token",
        })
        data = response.json()
    if response.is_error or not data.get("access_token"):
        raise HTTPException(status_code=401, detail="Google просит повторно подключить аккаунт.")
    access_token = data["access_token"]
    from .db import update_oauth_tokens
    update_oauth_tokens("google", linked["subject"], encrypt_token(access_token),
                        encrypt_token(data.get("refresh_token")), time.time() + int(data.get("expires_in", 3600)))
    return access_token, linked


@router.get("/api/youtube/subscriptions")
async def youtube_subscriptions(request: Request, page_token: str | None = None):
    from .security import current_user
    user_id = current_user(request)
    token, linked = await google_access_token(user_id)
    params = {"part": "snippet", "mine": "true", "maxResults": 50}
    if page_token:
        params["pageToken"] = page_token
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get("https://www.googleapis.com/youtube/v3/subscriptions", params=params,
                                    headers={"Authorization": f"Bearer {token}"})
        data = response.json()
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось получить подписки YouTube. Проверь доступ и попробуй подключить аккаунт заново.")
    items = []
    for row in data.get("items", []):
        snippet = row.get("snippet", {})
        resource = snippet.get("resourceId", {})
        items.append({"channelId": resource.get("channelId"), "title": snippet.get("title", "Канал"),
                      "description": snippet.get("description", ""),
                      "thumbnail": snippet.get("thumbnails", {}).get("default", {}).get("url", "")})
    return {"items": items, "nextPageToken": data.get("nextPageToken"), "source": "YouTube"}


@router.get("/api/youtube/liked")
async def youtube_liked(request: Request, page_token: str | None = None):
    from .security import current_user
    user_id = current_user(request)
    token, linked = await google_access_token(user_id)
    params = {"part": "snippet,contentDetails", "myRating": "like", "maxResults": 50}
    if page_token:
        params["pageToken"] = page_token
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get("https://www.googleapis.com/youtube/v3/videos", params=params,
                                    headers={"Authorization": f"Bearer {token}"})
        data = response.json()
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось получить понравившиеся видео YouTube.")
    items = []
    for row in data.get("items", []):
        snippet = row.get("snippet", {})
        thumbnails = snippet.get("thumbnails", {})
        thumbnail = (thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default") or {}).get("url", "")
        items.append({"videoId": row.get("id"), "title": snippet.get("title", "Видео"),
                      "description": snippet.get("description", ""), "channelTitle": snippet.get("channelTitle", "YouTube"),
                      "publishedAt": snippet.get("publishedAt", ""), "thumbnail": thumbnail})
    return {"items": items, "nextPageToken": data.get("nextPageToken"), "source": "YouTube"}


@router.get("/api/youtube/playlists")
async def youtube_playlists(request: Request, page_token: str | None = None):
    from .security import current_user
    user_id = current_user(request)
    token, linked = await google_access_token(user_id)
    params = {"part": "snippet,contentDetails", "mine": "true", "maxResults": 50}
    if page_token:
        params["pageToken"] = page_token
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get("https://www.googleapis.com/youtube/v3/playlists", params=params,
                                    headers={"Authorization": f"Bearer {token}"})
        data = response.json()
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось получить плейлисты YouTube.")
    items = []
    for row in data.get("items", []):
        snippet = row.get("snippet", {})
        thumbnails = snippet.get("thumbnails", {})
        thumbnail = (thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default") or {}).get("url", "")
        items.append({"playlistId": row.get("id"), "title": snippet.get("title", "Плейлист"),
                      "channelTitle": snippet.get("channelTitle", ""), "thumbnail": thumbnail,
                      "itemCount": row.get("contentDetails", {}).get("itemCount", 0)})
    return {"items": items, "nextPageToken": data.get("nextPageToken"), "source": "YouTube"}


@router.get("/api/youtube/playlist-items")
async def youtube_playlist_items(request: Request, playlist_id: str, page_token: str | None = None):
    from .security import current_user
    if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{10,64}", playlist_id):
        raise HTTPException(status_code=400, detail="Некорректный ID плейлиста.")
    user_id = current_user(request)
    token, linked = await google_access_token(user_id)
    params = {"part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": 50}
    if page_token:
        params["pageToken"] = page_token
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get("https://www.googleapis.com/youtube/v3/playlistItems", params=params,
                                    headers={"Authorization": f"Bearer {token}"})
        data = response.json()
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось получить видео плейлиста.")
    items = []
    for row in data.get("items", []):
        snippet = row.get("snippet", {})
        video_id = row.get("contentDetails", {}).get("videoId") or snippet.get("resourceId", {}).get("videoId")
        if not video_id or snippet.get("title") in {"Private video", "Deleted video"}:
            continue
        thumbnails = snippet.get("thumbnails", {})
        thumbnail = (thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default") or {}).get("url", "")
        items.append({"videoId": video_id, "title": snippet.get("title", "Видео"),
                      "description": snippet.get("description", ""),
                      "channelTitle": snippet.get("videoOwnerChannelTitle", "YouTube"),
                      "publishedAt": row.get("contentDetails", {}).get("videoPublishedAt", ""), "thumbnail": thumbnail})
    return {"items": items, "nextPageToken": data.get("nextPageToken"), "source": "YouTube"}


@router.get("/api/youtube/my-videos")
async def youtube_my_videos(request: Request, page_token: str | None = None):
    """Read the signed-in channel's uploads playlist. No upload/write scope is requested."""
    from .security import current_user
    user_id = current_user(request)
    token, _linked = await google_access_token(user_id)
    cache_key = f"youtube-my-videos::{user_id}::{page_token or 'first'}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    headers = {"Authorization": f"Bearer {token}"}

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            channel_response = await client.get(
                "https://www.googleapis.com/youtube/v3/channels",
                params={"part": "snippet,contentDetails", "mine": "true", "maxResults": 1},
                headers=headers,
            )
            channel_data = channel_response.json()
            if channel_response.is_error:
                raise HTTPException(status_code=502, detail="Не удалось получить канал YouTube. Переподключи Google / YouTube.")
            channels = channel_data.get("items", [])
            if not channels:
                payload = {"items": [], "nextPageToken": None, "source": "YouTube", "channel": None}
                set_cache(cache_key, payload, 300)
                return payload

            channel = channels[0]
            snippet = channel.get("snippet", {})
            uploads_id = channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            if not uploads_id:
                payload = {"items": [], "nextPageToken": None, "source": "YouTube", "channel": snippet.get("title")}
                set_cache(cache_key, payload, 300)
                return payload

            params = {"part": "snippet,contentDetails", "playlistId": uploads_id, "maxResults": 50}
            if page_token:
                params["pageToken"] = page_token
            videos_response = await client.get(
                "https://www.googleapis.com/youtube/v3/playlistItems", params=params, headers=headers
            )
            videos_data = videos_response.json()
    except httpx.RequestError:
        raise HTTPException(status_code=502, detail="Не удалось связаться с YouTube. Попробуй ещё раз.")

    if videos_response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось загрузить список твоих видео YouTube.")

    items = []
    for row in videos_data.get("items", []):
        item_snippet = row.get("snippet", {})
        video_id = (row.get("contentDetails", {}).get("videoId")
                    or item_snippet.get("resourceId", {}).get("videoId"))
        if not video_id or item_snippet.get("title") in {"Private video", "Deleted video"}:
            continue
        thumbs = item_snippet.get("thumbnails", {})
        thumbnail = (thumbs.get("maxres") or thumbs.get("high") or thumbs.get("medium")
                     or thumbs.get("default") or {}).get("url", "")
        items.append({
            "videoId": video_id,
            "title": item_snippet.get("title", "Видео"),
            "description": item_snippet.get("description", ""),
            "channelTitle": snippet.get("title", "Мой канал"),
            "channelId": channel.get("id", ""),
            "publishedAt": row.get("contentDetails", {}).get("videoPublishedAt") or item_snippet.get("publishedAt", ""),
            "thumbnail": thumbnail,
            "kind": "videos",
        })
    payload = {"items": items, "nextPageToken": videos_data.get("nextPageToken"),
               "source": "YouTube", "channel": snippet.get("title", "Мой канал")}
    set_cache(cache_key, payload, 300)
    return payload


@router.post("/api/youtube/disconnect")
async def youtube_disconnect(request: Request):
    from .security import optional_account
    from .db import get_account_oauth, connect
    account_id = optional_account(request)
    if not account_id:
        raise HTTPException(status_code=401, detail="Войди в аккаунт VideoHub.")
    linked = get_account_oauth(account_id, "google")
    if linked:
        try:
            refresh = decrypt_token(linked.get("refresh_token_enc"))
            access = decrypt_token(linked.get("access_token_enc"))
        except HTTPException:
            refresh = access = None
        token = refresh or access
        if token:
            try:
                async with httpx.AsyncClient(timeout=8) as client:
                    await client.post("https://oauth2.googleapis.com/revoke", params={"token": token})
            except httpx.RequestError:
                pass
        with connect() as conn:
            conn.execute("DELETE FROM oauth_accounts WHERE account_id=? AND provider='google'", (account_id,))
    return {"ok": True}


@router.delete("/api/account")
async def delete_account(request: Request):
    from .security import optional_account
    account_id = optional_account(request)
    if not account_id:
        raise HTTPException(status_code=401, detail="Войди в аккаунт VideoHub.")
    from .db import get_account_oauth, connect
    linked = get_account_oauth(account_id, "google")
    if linked:
        try:
            token = decrypt_token(linked.get("refresh_token_enc")) or decrypt_token(linked.get("access_token_enc"))
        except HTTPException:
            token = None
        if token:
            try:
                async with httpx.AsyncClient(timeout=8) as client:
                    await client.post("https://oauth2.googleapis.com/revoke", params={"token": token})
            except httpx.RequestError:
                pass
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for table in ("favorites", "history", "notes", "watch_later", "account_sessions", "oauth_accounts"):
            conn.execute(f"DELETE FROM {table} WHERE " + ("user_id=?" if table in {"favorites", "history", "notes", "watch_later"} else "account_id=?"), (account_id,))
        conn.execute("DELETE FROM search_log WHERE user_id=?", (account_id,))
        conn.execute("DELETE FROM user_interest_log WHERE user_id=?", (account_id,))
        conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
    from fastapi.responses import JSONResponse
    response = JSONResponse({"ok": True})
    response.delete_cookie(settings.session_cookie, path="/")
    return response
