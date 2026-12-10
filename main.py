import asyncio

import uvicorn

from app.config import settings
from app.main import app
from bot import run_bot


async def main() -> None:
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
