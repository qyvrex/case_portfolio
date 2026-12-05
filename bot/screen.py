"""Показ «экранов» бота: баннер с подписью (если в content.yaml задан banner) или обычный текст.

Все хендлеры показывают экраны через send_screen / edit_screen, поэтому вид бота настраивается в одном месте.
"""
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, LinkPreviewOptions, Message

from bot.content import Content

log = logging.getLogger(__name__)

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
NOT_MODIFIED = "message is not modified"

# Кэш file_id баннера: картинка загружается в Telegram один раз, дальше отправляется по id.
_file_ids: dict[str, str] = {}


async def send_screen(bot: Bot, chat_id: int, content: Content, text: str,
                      markup: InlineKeyboardMarkup) -> None:
    """Отправляет новый экран."""
    if content.banner is None:
        await bot.send_message(chat_id, text, reply_markup=markup, link_preview_options=NO_PREVIEW)
        return
    key = str(content.banner)
    photo = _file_ids.get(key) or FSInputFile(content.banner)
    sent = await bot.send_photo(chat_id, photo, caption=text, reply_markup=markup)
    if sent.photo:
        _file_ids[key] = sent.photo[-1].file_id


async def edit_screen(cb: CallbackQuery, content: Content, text: str,
                      markup: InlineKeyboardMarkup) -> None:
    """Меняет текущий экран на месте, чтобы чат не засорялся. Если нельзя, шлёт новый."""
    msg = cb.message
    try:
        if isinstance(msg, Message) and msg.photo:
            await msg.edit_caption(caption=text, reply_markup=markup)
        elif isinstance(msg, Message) and content.banner is None:
            await msg.edit_text(text, reply_markup=markup, link_preview_options=NO_PREVIEW)
        else:
            await send_screen(cb.bot, cb.from_user.id, content, text, markup)
    except TelegramBadRequest as e:
        if NOT_MODIFIED not in str(e):
            log.warning("Не удалось изменить сообщение, отправляю новое: %s", e)
            await send_screen(cb.bot, cb.from_user.id, content, text, markup)
    await cb.answer()
