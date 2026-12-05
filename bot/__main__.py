"""Точка входа: python -m bot"""
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand

from bot.config import load_settings
from bot.content import Content, load_content
from bot.handlers import ROUTERS

log = logging.getLogger(__name__)


async def setup_profile(bot: Bot, content: Content) -> None:
    """Команды и описание бота: то, что человек видит до нажатия «Запустить»."""
    await bot.set_my_commands([BotCommand(command="start", description="Главное меню")])
    try:
        if content.description is not None:
            await bot.set_my_description(content.description)
        if content.short_description is not None:
            await bot.set_my_short_description(content.short_description)
    except TelegramAPIError:
        # не критично: бот работает и без описания
        log.exception("Не удалось обновить описание бота")


async def main() -> None:
    settings = load_settings()
    logging.basicConfig(level=settings.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    content = load_content(settings.content_path)

    bot = Bot(settings.bot_token.get_secret_value(),
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    # settings и content попадают в хендлеры как аргументы (dependency injection aiogram)
    dp = Dispatcher(settings=settings, content=content)
    dp.include_routers(*ROUTERS)

    await setup_profile(bot, content)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
