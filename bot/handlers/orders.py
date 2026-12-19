"""Работа владельца с заявками: /orders, статусы, ответ клиенту и счёт из заявки.

Все хендлеры только для ADMIN_ID (фильтр IsAdmin на роутере).
"""
import html
import logging
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Settings
from bot.filters import IsAdmin
from bot.handlers.payments import NOT_CONFIGURED, pay_button
from bot.invoices import InvoiceStore
from bot.orders import CLOSED_STATUSES, OPEN_STATUSES, TRANSITIONS, Order, OrderStore
from bot.orders_ui import OrderCb, OrderListCb, card_markup, card_text, list_markup, list_text
from bot.payments import (admin_created_text, client_forward_text, invoice_card, money,
                          parse_invoice_args, pay_link)
from bot.screen import NO_PREVIEW

router = Router(name="orders")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
log = logging.getLogger(__name__)

STATUS_ACTIONS = frozenset(s for targets in TRANSITIONS.values() for s in targets)
CANCEL_CB = "ord_cancel"
DESCRIPTION_LIMIT = 120


class OwnerReply(StatesGroup):
    text = State()


class OwnerInvoice(StatesGroup):
    amount = State()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✖️ Отмена", callback_data=CANCEL_CB)]])


def default_description(order: Order) -> str:
    text = f"Заявка #{order.id}: {order.service or 'разработка'}"
    return text if len(text) <= DESCRIPTION_LIMIT else text[:DESCRIPTION_LIMIT - 1] + "…"


def parse_amount_and_description(text: str | None, order: Order):
    """«15000» → сумма и описание по умолчанию, «15000 Предоплата 50%» → своё описание."""
    raw = (text or "").strip()
    if raw and len(raw.split(maxsplit=1)) == 1:
        raw = f"{raw} {default_description(order)}"
    return parse_invoice_args(raw)


# ---------- список и карточка ----------

@router.message(Command("orders"))
async def cmd_orders(message: Message, orders: OrderStore, state: FSMContext) -> None:
    await state.clear()
    active = orders.by_status(OPEN_STATUSES)
    await message.answer(list_text(active, closed=False), reply_markup=list_markup(active, closed=False))


@router.callback_query(OrderListCb.filter())
async def switch_list(cb: CallbackQuery, callback_data: OrderListCb, orders: OrderStore) -> None:
    statuses = CLOSED_STATUSES if callback_data.closed else OPEN_STATUSES
    found = orders.by_status(statuses)
    await cb.answer()
    if isinstance(cb.message, Message):
        await cb.message.edit_text(list_text(found, callback_data.closed),
                                   reply_markup=list_markup(found, callback_data.closed))


@router.callback_query(OrderCb.filter(F.action == "show"))
async def show_order(cb: CallbackQuery, callback_data: OrderCb, orders: OrderStore) -> None:
    order = orders.get(callback_data.id)
    if order is None:
        await cb.answer("Заявка не найдена.", show_alert=True)
        return
    await cb.answer()
    if isinstance(cb.message, Message):
        await cb.message.answer(card_text(order), reply_markup=card_markup(order))


@router.callback_query(OrderCb.filter(F.action.in_(STATUS_ACTIONS)))
async def change_status(cb: CallbackQuery, callback_data: OrderCb, orders: OrderStore) -> None:
    try:
        order = orders.set_status(callback_data.id, callback_data.action, _now())
    except ValueError as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer("Статус обновлён")
    if isinstance(cb.message, Message):
        await cb.message.edit_text(card_text(order), reply_markup=card_markup(order))


# ---------- ответ клиенту ----------

@router.callback_query(OrderCb.filter(F.action == "reply"))
async def ask_reply(cb: CallbackQuery, callback_data: OrderCb, orders: OrderStore,
                    state: FSMContext) -> None:
    order = orders.get(callback_data.id)
    if order is None or not order.client_id:
        await cb.answer("Этому клиенту нельзя ответить из бота: он оставил заявку на сайте.",
                        show_alert=True)
        return
    await state.set_state(OwnerReply.text)
    await state.update_data(order_id=order.id)
    await cb.answer()
    if isinstance(cb.message, Message):
        await cb.message.answer(
            f"💬 Ответ по заявке #{order.id} для {html.escape(order.client_name)}.\n"
            "Пришли текст, фото или файл: бот передаст клиенту от своего имени.",
            reply_markup=_cancel_kb())


@router.message(OwnerReply.text)
async def send_reply(message: Message, bot: Bot, orders: OrderStore, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    order = orders.get(int(data.get("order_id", 0)))
    if order is None or not order.client_id:
        await message.answer("Заявка не найдена, ответ не отправлен.")
        return
    try:
        if message.text:
            await bot.send_message(order.client_id,
                                   f"💬 <b>Ответ по вашей заявке #{order.id}</b>\n\n"
                                   f"{html.escape(message.text)}", link_preview_options=NO_PREVIEW)
        else:
            await bot.send_message(order.client_id, f"💬 <b>Ответ по вашей заявке #{order.id}</b>")
            await message.copy_to(order.client_id)
    except TelegramAPIError as e:
        log.warning("Не удалось ответить клиенту %s по заявке #%s: %s", order.client_id, order.id, e)
        await message.answer("❌ Не получилось отправить: клиент, скорее всего, заблокировал бота. "
                             f"Напиши ему напрямую: {html.escape(order.contact or order.client_name)}")
        return
    await message.answer(f"✅ Отправлено клиенту по заявке #{order.id}. "
                         "Его ответ придёт сюда с кнопкой «Ответить».")


# ---------- счёт из заявки ----------

@router.callback_query(OrderCb.filter(F.action == "invoice"))
async def ask_amount(cb: CallbackQuery, callback_data: OrderCb, orders: OrderStore,
                     state: FSMContext) -> None:
    order = orders.get(callback_data.id)
    if order is None:
        await cb.answer("Заявка не найдена.", show_alert=True)
        return
    await state.set_state(OwnerInvoice.amount)
    await state.update_data(order_id=order.id)
    await cb.answer()
    who = "Бот сразу отправит его клиенту." if order.client_id else \
        "Клиент с сайта: пришлю сообщение со ссылкой, перешлёшь ему сам."
    if isinstance(cb.message, Message):
        await cb.message.answer(
            f"🧾 Счёт по заявке #{order.id}. Напиши сумму, можно с описанием:\n"
            f"<code>15000</code> или <code>7500 Предоплата 50%</code>\n"
            f"Без описания будет «{html.escape(default_description(order))}». {who}",
            reply_markup=_cancel_kb())


@router.message(OwnerInvoice.amount)
async def create_invoice(message: Message, bot: Bot, settings: Settings, orders: OrderStore,
                         invoices: InvoiceStore, state: FSMContext) -> None:
    data = await state.get_data()
    order = orders.get(int(data.get("order_id", 0)))
    if order is None:
        await state.clear()
        await message.answer("Заявка не найдена.")
        return
    try:
        amount, description = parse_amount_and_description(message.text, order)
    except ValueError as e:
        await message.answer(f"{e}\n\nПопробуй ещё раз или нажми «Отмена».", reply_markup=_cancel_kb())
        return
    await state.clear()
    invoice = invoices.create(amount, settings.platega_currency, description, _now())
    orders.attach_invoice(order.id, invoice.code, _now())
    if not settings.platega_enabled:
        await message.answer(f"⚠️ {NOT_CONFIGURED}")

    if order.client_id:
        try:
            await bot.send_message(order.client_id, invoice_card(invoice), reply_markup=pay_button(invoice.code))
            await message.answer(f"✅ Счёт <code>{invoice.code}</code> на {money(invoice.amount, invoice.currency)} "
                                 f"отправлен клиенту по заявке #{order.id}. Когда он оплатит, я напишу.")
            return
        except TelegramAPIError as e:
            log.warning("Не удалось отправить счёт клиенту %s: %s", order.client_id, e)
            await message.answer("❌ Клиенту не отправилось (возможно, он заблокировал бота). "
                                 "Перешли ему ссылку ниже.")
    me = await bot.me()
    await message.answer(admin_created_text(invoice))
    await message.answer(client_forward_text(invoice, pay_link(me.username or "", invoice.code)),
                         link_preview_options=NO_PREVIEW)


@router.callback_query(F.data == CANCEL_CB)
async def cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await cb.answer("Отменено")
    if isinstance(cb.message, Message):
        await cb.message.edit_reply_markup(reply_markup=None)
