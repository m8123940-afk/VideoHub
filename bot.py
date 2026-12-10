from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

from app.config import settings


dp = Dispatcher()


@dp.message(CommandStart())
async def start_handler(message: Message) -> None:
    if not settings.webapp_url.startswith("https://"):
        await message.answer("Приложение ещё не опубликовано. Сначала укажи HTTPS-адрес в WEBAPP_URL.")
        return

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="▶ Открыть VideoHub", web_app=WebAppInfo(url=settings.webapp_url))]
        ]
    )
    await message.answer(
        "Добро пожаловать в VideoHub!\n\n"
        "Здесь можно искать видео, открывать их во встроенном плеере, "
        "а также сохранять понравившееся в избранное.",
        reply_markup=keyboard,
    )


@dp.message()
async def help_handler(message: Message) -> None:
    await message.answer("Нажми /start, чтобы открыть VideoHub.")


async def run_bot() -> None:
    if not settings.bot_token:
        raise RuntimeError("Не задан BOT_TOKEN в .env")
    if not settings.webapp_url:
        raise RuntimeError("Не задан WEBAPP_URL в .env")

    bot = Bot(token=settings.bot_token)
    if settings.webapp_url.startswith("https://"):
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="VideoHub",
                    web_app=WebAppInfo(url=settings.webapp_url),
                )
            )
        except Exception as exc:
            print(f"Не удалось настроить кнопку меню бота: {exc}")

    print("Telegram-бот запущен. Нажми Ctrl+C для остановки.")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
