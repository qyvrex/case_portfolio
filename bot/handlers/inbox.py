"""Переписка с клиентом через бота. Любое сообщение клиента вне меню и брифа приходит владельцу:
если у клиента есть незакрытая заявка, то с пометкой «по заявке #N», иначе создаётся новая заявка.

Этот роутер должен стоять последним в ROUTERS: он ловит всё, что не поймали остальные.
"""
import html
import logging
from datetime import datetime, timezone

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Filter, StateFilter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, ReactionTypeEmoji

from bot.config import Settings
from bot.filters import is_admin
from bot.orders import BOT, NewOrder, Order, OrderStore
from bot.orders_ui import OrderCb, send_card

router = Router(name="inbox")
log = logging.getLogger(__name__)

ATTACHMENT = "📎 вложение (переслано ниже)"
NEW_ORDER_REPLY = ("✅ Получил! Это заявка #{id}. Отвечу прямо здесь, обычно в течение дня.\n"
                   "Меню бота: /start")
UNKNOWN_COMMAND = "Такой команды нет. Меню бота: /start"
SEEN = [ReactionTypeEmoji(emoji="👌")]


class FromClient(Filter):
    """Личное сообщение не от владельца."""

    async def __call__(self, message: Message, settings: Settings) -> bool:
        user = message.from_user
        return (message.chat.type == "private" and user is not None and not user.is_bot
                and not is_admin(user.id, settings))


def _summary(message: Message) -> str:
    return (message.text or message.caption or ATTACHMENT).strip()


def _followup_markup(order: Order) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💬 Ответить", callback_data=OrderCb(action="reply", id=order.id).pack()),
        InlineKeyboardButton(text="📋 Заявка", callback_data=OrderCb(action="show", id=order.id).pack()),
    ]])


async def client_message_to_owner(bot: Bot, settings: Settings, orders: OrderStore, message: Message,
                                  *, new_order: bool) -> tuple[Order, bool]:
    """Передаёт сообщение клиента владельцу. Возвращает заявку и True, если она только что создана."""
    user = message.from_user
    assert user is not None, "FromClient пропускает только сообщения с отправителем"
    existing = None if new_order else orders.latest_open_for_client(user.id)
    if existing is None:
        order = orders.create(NewOrder(
            source=BOT, client_id=user.id, client_name=user.full_name,
            contact=f"@{user.username}" if user.username else "", message=_summary(message),
        ), datetime.now(timezone.utc))
        await send_card(bot, settings.admin_id, order)
    else:
        order = existing
        await _send_followup(bot, settings, order, message)
    if settings.admin_id and not message.text:
        try:
            await message.forward(settings.admin_id)
        except TelegramAPIError:
            log.exception("Не удалось переслать вложение по заявке #%s", order.id)
    return order, existing is None


async def _send_followup(bot: Bot, settings: Settings, order: Order, message: Message) -> None:
    if not settings.admin_id:
        log.warning("ADMIN_ID не задан: сообщение по заявке #%s никуда не отправлено", order.id)
        return
    text = (f"💬 <b>Клиент пишет по заявке #{order.id}</b>\n"
            f'👤 <a href="tg://user?id={order.client_id}">{html.escape(order.client_name)}</a>\n\n'
            f"{html.escape(_summary(message))}")
    try:
        await bot.send_message(settings.admin_id, text, reply_markup=_followup_markup(order))
    except TelegramAPIError:
        log.exception("Не удалось передать владельцу сообщение по заявке #%s", order.id)


@router.message(StateFilter(None), FromClient())
async def from_client(message: Message, bot: Bot, settings: Settings, orders: OrderStore) -> None:
    if (message.text or "").startswith("/"):
        await message.answer(UNKNOWN_COMMAND)
        return
    order, created = await client_message_to_owner(bot, settings, orders, message, new_order=False)
    if created:
        await message.answer(NEW_ORDER_REPLY.format(id=order.id))
        return
    try:
        await message.react(SEEN)  # тихое «передал», без лишних сообщений в чате
    except TelegramAPIError:
        log.debug("Реакцию поставить не удалось", exc_info=True)
