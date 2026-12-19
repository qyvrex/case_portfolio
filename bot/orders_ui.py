"""Как заявки выглядят у владельца: карточка с кнопками, список /orders и отправка новой заявки в личку.

Отправку зовут все источники заявок (сайт, бриф, «Написать мне», сообщения клиента),
поэтому карточка везде одинаковая.
"""
import html
import logging
from datetime import timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.orders import DONE, NEW, REJECTED, SITE, WORK, Order

log = logging.getLogger(__name__)

DISPLAY_TZ = timezone(timedelta(hours=3))   # время в карточках по Минску (UTC+3 круглый год)
LIST_TITLE_LIMIT = 40
STATUS_LABELS = {NEW: "🆕 новая", WORK: "🛠 в работе", DONE: "✅ готово", REJECTED: "✖️ отказ"}
STATUS_ICONS = {NEW: "🆕", WORK: "🛠", DONE: "✅", REJECTED: "✖️"}


class OrderCb(CallbackData, prefix="ord"):
    action: str   # show, work, done, rejected, reply, invoice
    id: int


class OrderListCb(CallbackData, prefix="ordl"):
    closed: bool


def _client_line(order: Order) -> str:
    name = html.escape(order.client_name)
    if order.client_id:
        return f'👤 <a href="tg://user?id={order.client_id}">{name}</a>'
    return f"👤 {name}"


def card_text(order: Order) -> str:
    source = "с сайта" if order.source == SITE else "из бота"
    lines = [f"{STATUS_ICONS[order.status]} <b>Заявка #{order.id}</b> {source}", _client_line(order)]
    if order.contact:
        lines.append(f"📞 {html.escape(order.contact)}")
    for icon, label, value in (("🧩", "", order.service), ("💼", "Бизнес: ", order.business),
                               ("💰", "Бюджет: ", order.budget), ("⏱", "Сроки: ", order.deadline)):
        if value:
            lines.append(f"{icon} {label}{html.escape(value)}")
    if order.message:
        lines.append(f"\n{html.escape(order.message)}")
    created = order.created_at.astimezone(DISPLAY_TZ) if order.created_at else None
    footer = f"\nСтатус: {STATUS_LABELS[order.status]}"
    if created:
        footer += f", создана {created:%d.%m %H:%M}"
    lines.append(footer)
    if order.invoice_code:
        lines.append(f"🧾 Счёт <code>{order.invoice_code}</code>")
    return "\n".join(lines)


def card_markup(order: Order) -> InlineKeyboardMarkup:
    def button(text: str, action: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(text=text, callback_data=OrderCb(action=action, id=order.id).pack())

    status_row = {
        NEW: [button("🛠 В работу", WORK), button("✖️ Отказ", REJECTED)],
        WORK: [button("✅ Готово", DONE), button("✖️ Отказ", REJECTED)],
    }.get(order.status, [button("↩️ Вернуть в работу", WORK)])
    action_row = [button("🧾 Счёт", "invoice")]
    if order.client_id:
        action_row.insert(0, button("💬 Ответить", "reply"))
    return InlineKeyboardMarkup(inline_keyboard=[status_row, action_row])


def list_text(orders: list[Order], closed: bool) -> str:
    if closed:
        return "<b>Закрытые заявки</b>" if orders else "Закрытых заявок пока нет."
    if not orders:
        return "Активных заявок нет. Новые придут сюда, как только клиент оставит заявку."
    return f"<b>Активные заявки: {len(orders)}</b>\nНажми на заявку, чтобы открыть карточку."


def list_markup(orders: list[Order], closed: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for order in orders:
        title = f"{STATUS_ICONS[order.status]} #{order.id} {order.client_name}, {order.service or order.message}"
        if len(title) > LIST_TITLE_LIMIT:
            title = title[:LIST_TITLE_LIMIT - 1] + "…"
        kb.button(text=title, callback_data=OrderCb(action="show", id=order.id))
    kb.adjust(1)
    switch = "📂 Активные" if closed else "🗄 Закрытые"
    kb.row(InlineKeyboardButton(text=switch, callback_data=OrderListCb(closed=not closed).pack()))
    return kb.as_markup()


async def send_card(bot: Bot, chat_id: int | None, order: Order) -> bool:
    """Отправляет карточку заявки владельцу. False, если не получилось (заявка всё равно в базе)."""
    if not chat_id:
        log.warning("ADMIN_ID не задан: заявка #%s сохранена, но никому не отправлена", order.id)
        return False
    try:
        await bot.send_message(chat_id, card_text(order), reply_markup=card_markup(order))
        return True
    except TelegramAPIError:
        log.exception("Не удалось отправить владельцу заявку #%s", order.id)
        return False
