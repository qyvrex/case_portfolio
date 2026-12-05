"""Навигация по разделам: главное меню -> раздел -> элемент. Всё строится из content.yaml."""
from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from bot.content import Content
from bot.keyboards import Nav, item_menu, main_menu, section_menu

router = Router(name="navigation")


async def _show(cb: CallbackQuery, text: str, markup: InlineKeyboardMarkup) -> None:
    try:
        await cb.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
    except TelegramBadRequest:
        # сообщение не изменилось или его нельзя редактировать — просто шлём новое
        await cb.message.answer(text, reply_markup=markup, disable_web_page_preview=True)
    await cb.answer()


@router.callback_query(Nav.filter())
async def on_nav(cb: CallbackQuery, callback_data: Nav, content: Content) -> None:
    if not callback_data.section:
        await _show(cb, content.greeting, main_menu(content))
        return

    section = content.section(callback_data.section)
    if section is None:
        await cb.answer("Раздел не найден", show_alert=True)
        return

    if not callback_data.item:
        await _show(cb, section.text, section_menu(content, section))
        return

    item = next((i for i in section.items if i.id == callback_data.item), None)
    if item is None:
        await cb.answer("Не найдено", show_alert=True)
        return
    text = f"<b>{item.title}</b>\n\n{item.text}".strip()
    await _show(cb, text, item_menu(content, section, item.url, item.url_title))
