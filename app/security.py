import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import parse_qsl

from fastapi import HTTPException, Request

from .config import settings


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
    return f"pbkdf2_sha256$310000${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algorithm, rounds, salt_hex, digest_hex = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def session_token() -> str:
    return secrets.token_urlsafe(48)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_login_session(account_id: str) -> tuple[str, float]:
    token = session_token()
    expires = time.time() + settings.session_days * 86400
    from .db import create_session
    create_session(token_hash(token), account_id, expires)
    return token, expires


def telegram_user_id(init_data: str | None, request: Request) -> str:
    client_host = request.client.host if request.client else ""
    if settings.dev_mode and client_host in {"127.0.0.1", "::1", "localhost", "testclient"}:
        return "dev-local"
    if not settings.bot_token:
        raise HTTPException(status_code=503, detail="На сервере не настроен BOT_TOKEN.")
    if not init_data:
        raise HTTPException(status_code=401, detail="Открой приложение через Telegram.")
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", "")
        auth_date = int(pairs.get("auth_date", "0"))
        if not received_hash or not auth_date:
            raise ValueError("missing signature")
        if time.time() - auth_date > settings.initdata_max_age or auth_date - time.time() > 60:
            raise ValueError("expired init data")
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(pairs.items()))
        secret_key = hmac.new(b"WebAppData", settings.bot_token.encode(), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated_hash, received_hash):
            raise ValueError("invalid signature")
        user = json.loads(pairs["user"])
        return str(user["id"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(status_code=401, detail="Не удалось проверить вход Telegram. Закрой и открой приложение заново.")


def current_user(request: Request) -> str:
    cookie = request.cookies.get(settings.session_cookie, "")
    if cookie:
        from .db import get_session_account
        account_id = get_session_account(token_hash(cookie))
        if account_id:
            return account_id
    return telegram_user_id(request.headers.get("X-Telegram-Init-Data"), request)


def optional_account(request: Request) -> str | None:
    cookie = request.cookies.get(settings.session_cookie, "")
    if not cookie:
        return None
    from .db import get_session_account
    return get_session_account(token_hash(cookie))
