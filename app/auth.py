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
    secure = request.url.scheme == "https"
    # SameSite=None is required for Telegram Web (web.telegram.org), where the Mini App
    # runs inside a cross-site iframe; with "lax" the browser drops the cookie there and
    # the user appears logged out on every open.
    response.set_cookie(
        settings.session_cookie, token, max_age=max(1, int(expires - time.time())),
        httponly=True, secure=secure, samesite="none" if secure else "lax", path="/",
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
    secure = request.url.scheme == "https"
    response.delete_cookie(settings.session_cookie, path="/", secure=secure, samesite="none" if secure else "lax")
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
    # Ask for consent only when this account has no stored offline refresh token.
    # Once offline access is saved, ordinary reconnects avoid an unnecessary chooser/consent screen.
    from .db import get_account_oauth
    linked_google = get_account_oauth(account_id, "google") if account_id else None
    needs_offline_consent = not linked_google or not linked_google.get("refresh_token_enc")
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
            # youtube.force-ssl enables reading plus the explicit actions exposed
            # in VideoHub (ratings and subscribe/unsubscribe). No upload scope is requested.
            "scope": "openid email profile https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/youtube.force-ssl",
            "state": state,
            "nonce": nonce,
            "access_type": "offline",
            "include_granted_scopes": "true",
        }
        if needs_offline_consent:
            params["prompt"] = "consent"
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
                       time.time() + int(token_data.get("expires_in", 3600)), token_data.get("scope", ""))
    from .db import invalidate_cache_prefix
    invalidate_cache_prefix(f"youtube-my-channel-v1::{account_id}")
    invalidate_cache_prefix(f"youtube-subscriptions::{account_id}::")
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


def _require_youtube_write_scope(linked: dict[str, Any]) -> None:
    scopes = set(str(linked.get("scopes") or "").split())
    if not scopes.intersection({
        "https://www.googleapis.com/auth/youtube.force-ssl",
        "https://www.googleapis.com/auth/youtube",
    }):
        raise HTTPException(
            status_code=403,
            detail="Для лайков и подписок нужно переподключить Google / YouTube и разрешить управление оценками и подписками.",
        )


def _reserve_youtube_call(user_id: str, method: str, cost: int = 1) -> None:
    from .db import reserve_youtube_api_call
    from .config import settings
    try:
        reserve_youtube_api_call(
            user_id, method, cost,
            user_limit=settings.youtube_requests_per_user,
            shared_units_limit=settings.youtube_daily_shared_units,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc))


@router.get("/api/youtube/subscriptions")
async def youtube_subscriptions(request: Request, page_token: str | None = None):
    from .security import current_user
    from .db import upsert_youtube_subscriptions
    user_id = current_user(request)
    cache_key = f"youtube-subscriptions::{user_id}::{page_token or 'first'}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    token, linked = await google_access_token(user_id)
    params = {"part": "snippet", "mine": "true", "maxResults": 50}
    if page_token:
        params["pageToken"] = page_token
    _reserve_youtube_call(user_id, "subscriptions.list", 1)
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
        items.append({"subscriptionId": row.get("id"), "channelId": resource.get("channelId"), "title": snippet.get("title", "Канал"),
                      "description": snippet.get("description", ""),
                      "thumbnail": snippet.get("thumbnails", {}).get("default", {}).get("url", "")})
    upsert_youtube_subscriptions(user_id, items)
    payload = {"items": items, "nextPageToken": data.get("nextPageToken"), "source": "YouTube"}
    set_cache(cache_key, payload, 300)
    return payload


@router.get("/api/youtube/me")
async def youtube_my_channel(request: Request):
    """Return the signed-in YouTube channel identity, not the Google account profile."""
    from .security import current_user
    user_id = current_user(request)
    cache_key = f"youtube-my-channel-v1::{user_id}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    token, _linked = await google_access_token(user_id)
    _reserve_youtube_call(user_id, "channels.list", 1)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet,statistics,contentDetails", "mine": "true", "maxResults": 5},
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json()
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось получить профиль YouTube-канала.")
    rows = data.get("items", [])
    if not rows:
        result = {"connected": True, "channel": None, "notice": "У этого Google-аккаунта не найден YouTube-канал."}
    else:
        row = rows[0]
        snippet = row.get("snippet", {})
        stats = row.get("statistics", {})
        thumbs = snippet.get("thumbnails", {})
        result = {
            "connected": True,
            "channel": {
                "channelId": row.get("id", ""),
                "title": snippet.get("title", "Мой канал"),
                "description": snippet.get("description", ""),
                "handle": snippet.get("customUrl", ""),
                "thumbnail": (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", ""),
                "subscriberCount": None if stats.get("hiddenSubscriberCount") else stats.get("subscriberCount"),
                "videoCount": stats.get("videoCount"),
                "viewCount": stats.get("viewCount"),
                "uploadsPlaylistId": row.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads"),
            },
        }
    set_cache(cache_key, result, 300)
    return result


@router.get("/api/youtube/subscription-status")
async def youtube_subscription_status(request: Request, channel_id: str):
    import re
    from .security import current_user
    from .db import upsert_youtube_subscriptions, remove_youtube_subscription
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id):
        raise HTTPException(status_code=400, detail="Некорректный ID канала.")
    user_id = current_user(request)
    cache_key = f"youtube-subscription-status::{user_id}::{channel_id}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    token, _linked = await google_access_token(user_id)
    _reserve_youtube_call(user_id, "subscriptions.list", 1)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(
            "https://www.googleapis.com/youtube/v3/subscriptions",
            params={"part": "snippet", "mine": "true", "forChannelId": channel_id, "maxResults": 1},
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json()
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось проверить подписку YouTube.")
    rows = data.get("items", [])
    if rows:
        row = rows[0]
        snippet = row.get("snippet", {})
        sub = {
            "subscriptionId": row.get("id"), "channelId": channel_id,
            "title": snippet.get("title", "Канал"),
            "thumbnail": snippet.get("thumbnails", {}).get("default", {}).get("url", ""),
        }
        upsert_youtube_subscriptions(user_id, [sub])
        result = {"subscribed": True, "subscription": sub}
    else:
        remove_youtube_subscription(user_id, channel_id)
        result = {"subscribed": False, "subscription": None}
    set_cache(cache_key, result, 90)
    return result


@router.post("/api/youtube/subscriptions")
async def youtube_subscribe(request: Request):
    import re
    from .security import current_user
    from .db import upsert_youtube_subscriptions, invalidate_cache_prefix
    payload = await request.json()
    channel_id = str(payload.get("channelId", ""))
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id):
        raise HTTPException(status_code=400, detail="Некорректный ID канала.")
    user_id = current_user(request)
    token, linked = await google_access_token(user_id)
    _require_youtube_write_scope(linked)

    # Always verify against YouTube immediately before inserting. The cached
    # status endpoint may be a few seconds old if the user subscribed elsewhere.
    _reserve_youtube_call(user_id, "subscriptions.list", 1)
    async with httpx.AsyncClient(timeout=20) as client:
        lookup = await client.get(
            "https://www.googleapis.com/youtube/v3/subscriptions",
            params={"part": "snippet", "mine": "true", "forChannelId": channel_id, "maxResults": 1},
            headers={"Authorization": f"Bearer {token}"},
        )
        lookup_data = lookup.json()
    if lookup.is_error:
        raise HTTPException(status_code=502, detail="Не удалось проверить текущую подписку YouTube.")
    existing_rows = lookup_data.get("items", [])
    if existing_rows:
        row = existing_rows[0]
        snippet = row.get("snippet", {})
        existing = {
            "subscriptionId": row.get("id"), "channelId": channel_id,
            "title": snippet.get("title", str(payload.get("channelTitle") or "Канал"))[:200],
            "thumbnail": snippet.get("thumbnails", {}).get("default", {}).get("url", ""),
        }
        upsert_youtube_subscriptions(user_id, [existing])
        invalidate_cache_prefix(f"youtube-subscriptions::{user_id}::")
        set_cache(f"youtube-subscription-status::{user_id}::{channel_id}", {"subscribed": True, "subscription": existing}, 90)
        return {"ok": True, "subscribed": True, "alreadySubscribed": True, "subscription": existing}

    _reserve_youtube_call(user_id, "subscriptions.insert", 50)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            "https://www.googleapis.com/youtube/v3/subscriptions",
            params={"part": "snippet"},
            json={"snippet": {"resourceId": {"kind": "youtube#channel", "channelId": channel_id}}},
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json() if response.content else {}
    if response.is_error:
        reason = ""
        try:
            reason = data["error"]["errors"][0].get("reason", "")
        except (KeyError, IndexError, TypeError):
            pass
        if reason == "quotaExceeded":
            raise HTTPException(status_code=429, detail="YouTube исчерпал общую квоту операций. Попробуй позже.")
        raise HTTPException(status_code=502, detail=data.get("error", {}).get("message", "Не удалось подписаться на канал YouTube."))
    snippet = data.get("snippet", {})
    channel = {
        "subscriptionId": data.get("id"), "channelId": channel_id,
        "title": snippet.get("title", str(payload.get("channelTitle") or "Канал"))[:200],
        "thumbnail": snippet.get("thumbnails", {}).get("default", {}).get("url", ""),
    }
    upsert_youtube_subscriptions(user_id, [channel])
    invalidate_cache_prefix(f"youtube-subscriptions::{user_id}::")
    set_cache(f"youtube-subscription-status::{user_id}::{channel_id}", {"subscribed": True, "subscription": channel}, 90)
    return {"ok": True, "subscribed": True, "subscription": channel}


@router.delete("/api/youtube/subscriptions/{channel_id}")
async def youtube_unsubscribe(channel_id: str, request: Request):
    import re
    from .security import current_user
    from .db import get_youtube_subscription, remove_youtube_subscription, invalidate_cache_prefix
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id):
        raise HTTPException(status_code=400, detail="Некорректный ID канала.")
    user_id = current_user(request)
    token, linked = await google_access_token(user_id)
    _require_youtube_write_scope(linked)

    # Resolve the actual subscription resource ID; YouTube does not delete by channelId.
    _reserve_youtube_call(user_id, "subscriptions.list", 1)
    async with httpx.AsyncClient(timeout=20) as client:
        lookup = await client.get(
            "https://www.googleapis.com/youtube/v3/subscriptions",
            params={"part": "snippet", "mine": "true", "forChannelId": channel_id, "maxResults": 1},
            headers={"Authorization": f"Bearer {token}"},
        )
        lookup_data = lookup.json()
    if lookup.is_error:
        raise HTTPException(status_code=502, detail="Не удалось проверить подписку YouTube.")
    rows = lookup_data.get("items", [])
    if not rows:
        remove_youtube_subscription(user_id, channel_id)
        invalidate_cache_prefix(f"youtube-subscriptions::{user_id}::")
        return {"ok": True, "subscribed": False, "alreadyUnsubscribed": True}

    subscription_id = rows[0].get("id")
    if not subscription_id:
        raise HTTPException(status_code=502, detail="YouTube не вернул идентификатор подписки.")
    _reserve_youtube_call(user_id, "subscriptions.delete", 50)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.delete(
            "https://www.googleapis.com/youtube/v3/subscriptions",
            params={"id": subscription_id},
            headers={"Authorization": f"Bearer {token}"},
        )
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось отменить подписку YouTube.")
    remove_youtube_subscription(user_id, channel_id)
    invalidate_cache_prefix(f"youtube-subscriptions::{user_id}::")
    set_cache(f"youtube-subscription-status::{user_id}::{channel_id}", {"subscribed": False, "subscription": None}, 90)
    return {"ok": True, "subscribed": False}


@router.get("/api/youtube/rating")
async def youtube_video_rating(request: Request, video_id: str):
    import re
    from .security import current_user
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise HTTPException(status_code=400, detail="Некорректный ID видео.")
    user_id = current_user(request)
    cache_key = f"youtube-rating::{user_id}::{video_id}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    token, _linked = await google_access_token(user_id)
    _reserve_youtube_call(user_id, "videos.getRating", 1)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(
            "https://www.googleapis.com/youtube/v3/videos/getRating", params={"id": video_id},
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json()
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось получить твою оценку видео YouTube.")
    rating = next((row.get("rating", "none") for row in data.get("items", []) if row.get("videoId") == video_id), "none")
    result = {"rating": rating if rating in {"like", "dislike"} else "none"}
    set_cache(cache_key, result, 30)
    return result


@router.post("/api/youtube/rating")
async def youtube_rate_video(request: Request):
    import re
    from .security import current_user
    from .db import save_recommendation_event, invalidate_cache_prefix
    payload = await request.json()
    video_id = str(payload.get("videoId", ""))
    rating = str(payload.get("rating", ""))
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) or rating not in {"like", "dislike", "none"}:
        raise HTTPException(status_code=400, detail="Некорректная оценка видео.")
    user_id = current_user(request)
    token, linked = await google_access_token(user_id)
    _require_youtube_write_scope(linked)
    _reserve_youtube_call(user_id, "videos.rate", 50)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            "https://www.googleapis.com/youtube/v3/videos/rate",
            params={"id": video_id, "rating": rating},
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json() if response.content else {}
    if response.is_error:
        reason = ""
        try:
            reason = data["error"]["errors"][0].get("reason", "")
        except (KeyError, IndexError, TypeError):
            pass
        if reason == "quotaExceeded":
            raise HTTPException(status_code=429, detail="YouTube исчерпал общую квоту операций. Попробуй позже.")
        raise HTTPException(status_code=502, detail=data.get("error", {}).get("message", "Не удалось сохранить оценку YouTube."))
    item = payload.get("video") if isinstance(payload.get("video"), dict) else {}
    # Store only a small, validated metadata record used by the recommendation
    # engine; never persist arbitrary client-supplied fields.
    item = {
        "videoId": video_id,
        "title": str(item.get("title") or "Видео")[:300],
        "description": str(item.get("description") or "")[:1000],
        "channelTitle": str(item.get("channelTitle") or "Канал YouTube")[:200],
        "channelId": str(item.get("channelId") or "")[:30],
        "categoryId": str(item.get("categoryId") or "")[:3],
        "publishedAt": str(item.get("publishedAt") or "")[:40],
        "thumbnail": str(item.get("thumbnail") or "")[:1000],
        "kind": item.get("kind") if item.get("kind") in {"videos", "shorts"} else "videos",
    }
    event_type = {"like": "liked", "dislike": "disliked", "none": "rating_removed"}[rating]
    save_recommendation_event(user_id, event_type, item)
    invalidate_cache_prefix(f"youtube-ratings::{user_id}::")
    set_cache(f"youtube-rating::{user_id}::{video_id}", {"rating": rating}, 30)
    return {"ok": True, "rating": rating}


@router.get("/api/youtube/ratings")
async def youtube_video_ratings(request: Request, ids: str):
    """Read the current user's ratings for a batch of videos in one API call."""
    import re
    from .security import current_user
    video_ids = list(dict.fromkeys(item for item in ids.split(",") if re.fullmatch(r"[A-Za-z0-9_-]{11}", item)))[:50]
    if not video_ids:
        raise HTTPException(status_code=400, detail="Укажи корректные ID видео.")
    user_id = current_user(request)
    cache_key = f"youtube-ratings::{user_id}::" + ",".join(sorted(video_ids))
    cached = get_cache(cache_key)
    if cached is not None:
        return cached
    token, _linked = await google_access_token(user_id)
    _reserve_youtube_call(user_id, "videos.getRating", 1)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(
            "https://www.googleapis.com/youtube/v3/videos/getRating",
            params={"id": ",".join(video_ids)},
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json()
    if response.is_error:
        raise HTTPException(status_code=502, detail="Не удалось получить оценки YouTube.")
    ratings = {
        str(row.get("videoId")): row.get("rating", "none")
        for row in data.get("items", [])
        if row.get("videoId") in video_ids
    }
    result = {"ratings": {video_id: ratings.get(video_id, "none") for video_id in video_ids}}
    set_cache(cache_key, result, 30)
    return result


@router.get("/api/youtube/liked")
async def youtube_liked(request: Request, page_token: str | None = None):
    from .security import current_user
    user_id = current_user(request)
    token, linked = await google_access_token(user_id)
    params = {"part": "snippet,contentDetails", "myRating": "like", "maxResults": 50}
    if page_token:
        params["pageToken"] = page_token
    _reserve_youtube_call(user_id, "videos.list", 1)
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
    _reserve_youtube_call(user_id, "playlists.list", 1)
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
    _reserve_youtube_call(user_id, "playlistItems.list", 1)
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
            _reserve_youtube_call(user_id, "channels.list", 1)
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
            _reserve_youtube_call(user_id, "playlistItems.list", 1)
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
        user_tables = {
            "favorites", "history", "notes", "watch_later", "youtube_api_usage",
            "recommendation_events", "recommendation_cursors", "youtube_subscriptions", "search_log", "user_interest_log",
        }
        for table in ("favorites", "history", "notes", "watch_later", "youtube_api_usage",
                      "recommendation_events", "recommendation_cursors", "youtube_subscriptions", "account_sessions", "oauth_accounts"):
            conn.execute(f"DELETE FROM {table} WHERE " + ("user_id=?" if table in user_tables else "account_id=?"), (account_id,))
        conn.execute("DELETE FROM search_log WHERE user_id=?", (account_id,))
        conn.execute("DELETE FROM user_interest_log WHERE user_id=?", (account_id,))
        conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
    from fastapi.responses import JSONResponse
    response = JSONResponse({"ok": True})
    secure = request.url.scheme == "https"
    response.delete_cookie(settings.session_cookie, path="/", secure=secure, samesite="none" if secure else "lax")
    return response


# ---------------- Session backup / restore (works on free Render without a disk) ----------------
# The Mini App stores an encrypted snapshot in Telegram CloudStorage (kept by Telegram per user
# and bot) or, outside Telegram, in localStorage. If the server's SQLite file was wiped by a
# restart, the app sends the snapshot back and the account, its Google link and the main
# recommendation signals are recreated. The snapshot is encrypted with a server-side key, so
# the client can neither read nor forge it.

def _backup_fernet() -> Fernet:
    import hashlib
    if settings.token_encryption_key:
        try:
            return Fernet(settings.token_encryption_key.encode("ascii"))
        except (ValueError, TypeError):
            pass
    if not settings.bot_token:
        raise HTTPException(status_code=503, detail="Нет ключа для резервной копии сессии.")
    key = base64.urlsafe_b64encode(hashlib.sha256(b"videohub-backup:" + settings.bot_token.encode()).digest())
    return Fernet(key)


def _telegram_id(request: Request) -> str | None:
    from .security import telegram_user_id
    init_data = request.headers.get("X-Telegram-Init-Data")
    if not init_data:
        return None
    try:
        return telegram_user_id(init_data, request)
    except HTTPException:
        return None


@router.get("/api/auth/backup")
async def session_backup(request: Request):
    import zlib
    from .security import current_user
    from .db import export_account_backup
    user_id = current_user(request)
    data = export_account_backup(user_id)
    if not data:
        return {"blob": None}
    data["tg"] = _telegram_id(request)
    data["at"] = time.time()
    raw = zlib.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), 9)
    # Trim the least important lists if the snapshot gets too big for CloudStorage (8 x 4 KB).
    for key in ("history", "later", "favorites", "likes", "subs"):
        if len(raw) < 17000:
            break
        data[key] = data.get(key, [])[: len(data.get(key, [])) // 3]
        raw = zlib.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), 9)
    return {"blob": _backup_fernet().encrypt(raw).decode(), "user": user_id}


@router.post("/api/auth/restore")
async def session_restore(payload: dict[str, Any], request: Request):
    import zlib
    from fastapi.responses import JSONResponse
    from .db import get_account, import_account_backup
    blob = str(payload.get("blob") or "")
    if not blob or len(blob) > 40000:
        raise HTTPException(status_code=400, detail="Нет данных для восстановления.")
    try:
        data = json.loads(zlib.decompress(_backup_fernet().decrypt(blob.encode(), ttl=180 * 86400)))
    except Exception:
        return JSONResponse({"ok": False, "reason": "invalid"}, status_code=200)
    tg = _telegram_id(request)
    if data.get("tg") and tg and str(data["tg"]) != str(tg):
        return JSONResponse({"ok": False, "reason": "other-user"}, status_code=200)
    if data.get("tg") and not tg and not settings.dev_mode:
        return JSONResponse({"ok": False, "reason": "telegram-required"}, status_code=200)
    user_id = import_account_backup(data)
    if not user_id:
        return JSONResponse({"ok": False, "reason": "invalid"}, status_code=200)
    result = JSONResponse({"ok": True, "account": bool(user_id.startswith("acct_") and get_account(user_id))})
    if user_id.startswith("acct_") and get_account(user_id):
        _set_session(result, request, user_id)
    return result
