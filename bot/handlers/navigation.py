"""Навигация по разделам: главное меню -> раздел -> элемент. Всё строится из content.yaml."""
from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from bot.content import Content
from bot.keyboards import Nav, item_menu, main_menu, section_menu
from bot.screen import edit_screen

router = Router(name="navigation")


@router.callback_query(Nav.filter())
async def on_nav(cb: CallbackQuery, callback_data: Nav, content: Content, state: FSMContext) -> None:
    # Ушли из «Написать мне» кнопкой «Назад»: больше не ждём сообщение для пересылки.
    await state.clear()
    if not callback_data.section:
        await edit_screen(cb, content, content.greeting, main_menu(content))
        return

    section = content.section(callback_data.section)
    if section is None:
        await cb.answer("Раздел не найден", show_alert=True)
        return

    if not callback_data.item:
        await edit_screen(cb, content, section.text, section_menu(content, section))
        return

    item = next((i for i in section.items if i.id == callback_data.item), None)
    if item is None:
        await cb.answer("Не найдено", show_alert=True)
        return
    text = f"<b>{item.title}</b>\n\n{item.text}".strip()
    await edit_screen(cb, content, text, item_menu(content, section, item.url, item.url_title, item.id))
