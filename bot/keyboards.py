"""Инлайн-клавиатуры. Callback data делаем через CallbackData-фабрики, чтобы не путаться в строках."""
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.content import Content, Section


class Nav(CallbackData, prefix="nav"):
    section: str = ""   # пусто = главное меню
    item: str = ""      # пусто = список раздела


class BriefStart(CallbackData, prefix="brf"):
    """«Хочу такой же» в карточке: запускает бриф, в заявку попадёт название карточки."""
    section: str
    item: str


CONTACT_CB = "contact"
MENU_COLUMNS = 2


def _contact_row(text: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=CONTACT_CB)


def main_menu(content: Content) -> InlineKeyboardMarkup:
    """Разделы сеткой по 2, «Написать мне» отдельной широкой строкой, под ней ссылки на документы."""
    kb = InlineKeyboardBuilder()
    for s in content.sections:
        kb.button(text=s.button, callback_data=Nav(section=s.id))
    kb.adjust(MENU_COLUMNS)
    if content.contact_button:
        kb.row(_contact_row(content.contact_button))
    if content.menu_links:
        kb.row(*(InlineKeyboardButton(text=link.title, url=link.url) for link in content.menu_links))
    return kb.as_markup()


def section_menu(content: Content, section: Section) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for item in section.items:
        kb.button(text=item.title, callback_data=Nav(section=section.id, item=item.id))
    for link in section.links:
        kb.button(text=link.title, url=link.url)
    kb.adjust(1)
    kb.row(InlineKeyboardButton(text=content.back_button, callback_data=Nav().pack()))
    return kb.as_markup()


def item_menu(content: Content, section: Section, url: str | None, url_title: str,
              item_id: str = "") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if url:
        kb.row(InlineKeyboardButton(text=url_title, url=url))
    if content.item_contact_button:
        brief = BriefStart(section=section.id, item=item_id).pack() if item_id else CONTACT_CB
        kb.row(InlineKeyboardButton(text=content.item_contact_button, callback_data=brief))
    kb.row(InlineKeyboardButton(text=content.back_button, callback_data=Nav(section=section.id).pack()))
    return kb.as_markup()


def back_to_main(content: Content) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=content.back_button, callback_data=Nav())
    return kb.as_markup()
