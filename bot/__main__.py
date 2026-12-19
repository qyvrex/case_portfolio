"""Точка входа: python -m bot"""
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, BotCommandScopeChat

from bot import api
from bot.config import Settings, load_settings
from bot.content import Content, load_content
from bot.handlers import ROUTERS
from bot.invoices import InvoiceStore
from bot.orders import OrderStore
from bot.payments_watch import watch_payments
from bot.platega import Platega

log = logging.getLogger(__name__)


ADMIN_COMMANDS = [
    BotCommand(command="start", description="Главное меню"),
    BotCommand(command="orders", description="Заявки клиентов"),
    BotCommand(command="invoice", description="Выставить счёт: /invoice 15000 Описание"),
    BotCommand(command="invoices", description="Последние счета"),
]


async def setup_profile(bot: Bot, content: Content, settings: Settings) -> None:
    """Команды и описание бота: то, что человек видит до нажатия «Запустить»."""
    await bot.set_my_commands([BotCommand(command="start", description="Главное меню")])
    try:
        if settings.admin_id:
            # команды счетов видны только владельцу
            await bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=settings.admin_id))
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

    invoices = InvoiceStore(settings.data_dir / "invoices.db")
    orders = OrderStore(settings.data_dir / "orders.db")
    platega = make_platega(settings)

    bot = Bot(settings.bot_token.get_secret_value(),
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    # эти объекты попадают в хендлеры как аргументы (dependency injection aiogram)
    dp = Dispatcher(settings=settings, content=content, invoices=invoices, orders=orders,
                    platega=platega)
    dp.include_routers(*ROUTERS)

    await setup_profile(bot, content, settings)
    await bot.delete_webhook(drop_pending_updates=True)
    watcher = asyncio.create_task(watch_payments(bot, invoices, platega, settings)) if platega else None
    runner = None
    if settings.api_port:
        runner = await api.start(api.build_app(settings, content, bot, orders), settings.api_host, settings.api_port)
    try:
        await dp.start_polling(bot)
    finally:
        if watcher:
            watcher.cancel()
        if runner:
            await runner.cleanup()
        invoices.close()
        orders.close()


def make_platega(settings: Settings) -> Platega | None:
    if not settings.platega_enabled:
        log.warning("Platega не настроена (PLATEGA_MERCHANT_ID / PLATEGA_SECRET): счета без оплаты")
        return None
    assert settings.platega_merchant_id and settings.platega_secret
    return Platega(settings.platega_merchant_id, settings.platega_secret.get_secret_value(),
                   settings.platega_api_url)


if __name__ == "__main__":
    asyncio.run(main())
