"""Инлайн-клавиатуры. Callback data делаем через CallbackData-фабрики, чтобы не путаться в строках."""
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.content import Content, Section


class Nav(CallbackData, prefix="nav"):
    section: str = ""   # пусто = главное меню
    item: str = ""      # пусто = список раздела


CONTACT_CB = "contact"


def main_menu(content: Content) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in content.sections:
        kb.button(text=s.button, callback_data=Nav(section=s.id))
    if content.contact_button:
        kb.button(text=content.contact_button, callback_data=CONTACT_CB)
    kb.adjust(2)
    return kb.as_markup()


def section_menu(content: Content, section: Section) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for item in section.items:
        kb.button(text=item.title, callback_data=Nav(section=section.id, item=item.id))
    for link in section.links:
        kb.button(text=link.title, url=link.url)
    kb.button(text=content.back_button, callback_data=Nav())
    kb.adjust(1)
    return kb.as_markup()


def item_menu(content: Content, section: Section, url: str | None, url_title: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if url:
        kb.button(text=url_title, url=url)
    kb.button(text=content.back_button, callback_data=Nav(section=section.id))
    kb.adjust(1)
    return kb.as_markup()


def back_to_main(content: Content) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=content.back_button, callback_data=Nav())
    return kb.as_markup()
