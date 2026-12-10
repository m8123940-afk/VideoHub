import asyncio

import uvicorn

from app.config import settings
from app.main import app
from bot import run_bot


def _warn_if_sessions_can_be_lost() -> None:
    """Sessions live in SQLite. On hosts like Render the project folder is wiped on
    every deploy/restart unless DATABASE_PATH points at a persistent disk."""
    import os
    from pathlib import Path

    db_path = Path(settings.database_path)
    on_render = bool(os.getenv("RENDER"))
    if on_render and not db_path.is_absolute():
        print(
            "ВНИМАНИЕ: DATABASE_PATH указывает на папку проекта. На Render после каждого "
            "перезапуска база очищается, и все входы слетают. Подключи Persistent Disk "
            "(например, mount path /var/data) и задай DATABASE_PATH=/var/data/videohub.sqlite3."
        )


async def main() -> None:
    _warn_if_sessions_can_be_lost()
    if not settings.bot_token:
        raise SystemExit("Не задан BOT_TOKEN. Скопируй .env.example в .env и вставь токен бота.")
    if not settings.webapp_url:
        raise SystemExit("Не задан WEBAPP_URL. Для Telegram Mini App нужен публичный HTTPS-адрес.")

    server_config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
    server = uvicorn.Server(server_config)
    await asyncio.gather(server.serve(), run_bot())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("VideoHub остановлен.")
