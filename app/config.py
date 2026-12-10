from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    bot_token: str = os.getenv("BOT_TOKEN", "").strip()
    youtube_api_key: str = os.getenv("YOUTUBE_API_KEY", "").strip()
    webapp_url: str = os.getenv("WEBAPP_URL", "").strip()
    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = int(os.getenv("PORT", "8000"))
    dev_mode: bool = os.getenv("DEV_MODE", "0").strip() == "1"
    # These are application-side safety limits. YouTube's actual project quotas
    # are enforced separately below and can only be raised in Google Cloud.
    daily_search_limit: int = max(1, int(os.getenv("DAILY_SEARCH_LIMIT", "100")))
    youtube_project_search_limit: int = max(1, int(os.getenv("YOUTUBE_PROJECT_SEARCH_LIMIT", "100")))
    youtube_requests_per_user: int = max(1, int(os.getenv("YOUTUBE_REQUESTS_PER_USER", "100")))
    youtube_daily_shared_units: int = max(1, int(os.getenv("YOUTUBE_DAILY_SHARED_UNITS", "10000")))
    cache_ttl_seconds: int = max(30, int(os.getenv("CACHE_TTL_SECONDS", "600")))
    initdata_max_age: int = max(300, int(os.getenv("TELEGRAM_INITDATA_MAX_AGE", "86400")))
    database_path: str = os.getenv("DATABASE_PATH", "data/videohub.sqlite3")
    session_cookie: str = os.getenv("SESSION_COOKIE", "videohub_session")
    session_days: int = max(1, int(os.getenv("SESSION_DAYS", "30")))
    google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    google_redirect_uri: str = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
    apple_client_id: str = os.getenv("APPLE_CLIENT_ID", "").strip()
    apple_team_id: str = os.getenv("APPLE_TEAM_ID", "").strip()
    apple_key_id: str = os.getenv("APPLE_KEY_ID", "").strip()
    apple_private_key_path: str = os.getenv("APPLE_PRIVATE_KEY_PATH", "").strip()
    apple_redirect_uri: str = os.getenv("APPLE_REDIRECT_URI", "").strip()
    token_encryption_key: str = os.getenv("TOKEN_ENCRYPTION_KEY", "").strip()
    support_email: str = os.getenv("SUPPORT_EMAIL", "").strip()

    def ensure_paths(self) -> None:
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_paths()
