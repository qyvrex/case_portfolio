"""Счета: владелец создаёт их командой /invoice, клиент открывает ссылку t.me/<бот>?start=pay_<код> и платит."""
import logging
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart, Filter
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from bot.config import Settings
from bot.invoices import CANCELED, CONFIRMED, PENDING, InvoiceStore
from bot.payments import (DEEP_LINK_PREFIX, admin_created_text, client_forward_text, invoice_card,
                          invoices_list_text, parse_invoice_args, pay_link, payment_for, settle)
from bot.platega import Payer, Platega, PlategaError
from bot.screen import NO_PREVIEW

router = Router(name="payments")
log = logging.getLogger(__name__)

NOT_CONFIGURED = "Оплата пока не подключена: впиши PLATEGA_MERCHANT_ID и PLATEGA_SECRET в .env."
PLATEGA_DOWN = "Платёжный сервис сейчас не отвечает. Попробуйте через пару минут."


class PayCb(CallbackData, prefix="pay"):
    action: str   # "go": получить ссылку, "check": проверить оплату
    code: str


class IsAdmin(Filter):
    async def __call__(self, message: Message, settings: Settings) -> bool:
        user = message.from_user
        return bool(settings.admin_id) and user is not None and user.id == settings.admin_id


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _payer(user: User) -> Payer:
    return Payer(telegram_id=user.id, name=f"@{user.username}" if user.username else user.full_name)


def _pay_button(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💳 Оплатить", callback_data=PayCb(action="go", code=code).pack()),
    ]])


def _checkout_buttons(code: str, url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Перейти к оплате", url=url)],
        [InlineKeyboardButton(text="🔄 Я оплатил, проверить",
                              callback_data=PayCb(action="check", code=code).pack())],
    ])


# ---------- владелец ----------

@router.message(Command("invoice"), IsAdmin())
async def cmd_invoice(message: Message, command: CommandObject, bot: Bot,
                      settings: Settings, invoices: InvoiceStore) -> None:
    try:
        amount, description = parse_invoice_args(command.args)
    except ValueError as e:
        await message.answer(str(e))
        return
    invoice = invoices.create(amount, settings.platega_currency, description, _now())
    me = await bot.me()
    await message.answer(admin_created_text(invoice))
    await message.answer(client_forward_text(invoice, pay_link(me.username or "", invoice.code)),
                         link_preview_options=NO_PREVIEW)
    if not settings.platega_enabled:
        await message.answer(f"⚠️ {NOT_CONFIGURED}")


@router.message(Command("invoices"), IsAdmin())
async def cmd_invoices(message: Message, invoices: InvoiceStore) -> None:
    await message.answer(invoices_list_text(invoices.recent()))


# ---------- клиент ----------

@router.message(CommandStart(deep_link=True, magic=F.args.startswith(DEEP_LINK_PREFIX)))
async def open_invoice(message: Message, command: CommandObject, invoices: InvoiceStore,
                       state: FSMContext) -> None:
    await state.clear()  # если клиент был в «Написать мне», ссылка на счёт его оттуда выводит
    code = (command.args or "").removeprefix(DEEP_LINK_PREFIX)
    invoice = invoices.get(code)
    if invoice is None:
        await message.answer("Счёт не найден. Возможно, ссылка скопирована не полностью. "
                             "Нажмите /start → «Написать мне», и я пришлю её заново.")
        return
    markup = None if invoice.is_paid else _pay_button(invoice.code)
    await message.answer(invoice_card(invoice), reply_markup=markup)


@router.callback_query(PayCb.filter(F.action == "go"))
async def go_pay(cb: CallbackQuery, callback_data: PayCb, settings: Settings,
                 invoices: InvoiceStore, platega: Platega | None) -> None:
    invoice = invoices.get(callback_data.code)
    if invoice is None or invoice.is_paid or not isinstance(cb.message, Message):
        await cb.answer("Счёт уже оплачен или не найден.", show_alert=True)
        return
    if platega is None:
        log.warning("Клиент %s нажал «Оплатить», но Platega не настроена", cb.from_user.id)
        await cb.answer("Оплата временно недоступна. Напишите мне.", show_alert=True)
        return
    try:
        payment = await payment_for(invoices, platega, settings, invoice, _payer(cb.from_user), _now())
    except PlategaError:
        log.exception("Не удалось создать платёж по счёту %s", invoice.code)
        await cb.answer(PLATEGA_DOWN, show_alert=True)
        return
    await cb.message.edit_text(
        f"{invoice_card(invoice)}\n\nСсылка на оплату действует 15 минут. "
        "Не успели? Откройте ссылку на счёт ещё раз, бот выдаст новую.",
        reply_markup=_checkout_buttons(invoice.code, payment.url),
    )
    await cb.answer()


@router.callback_query(PayCb.filter(F.action == "check"))
async def check_pay(cb: CallbackQuery, callback_data: PayCb, bot: Bot, settings: Settings,
                    invoices: InvoiceStore, platega: Platega | None) -> None:
    invoice = invoices.get(callback_data.code)
    payment = invoices.latest_payment(callback_data.code, cb.from_user.id)
    if invoice is None or payment is None or platega is None:
        await cb.answer("Платёж не найден. Нажмите «Оплатить» ещё раз.", show_alert=True)
        return
    status = CONFIRMED if invoice.is_paid else payment.status
    if status == PENDING:
        try:
            status = await platega.status(payment.tx_id)
        except PlategaError:
            log.exception("Не удалось проверить платёж %s", payment.tx_id)
            await cb.answer(PLATEGA_DOWN, show_alert=True)
            return
        await settle(bot, invoices, settings, payment, status, _now())

    if status == CONFIRMED:
        await cb.answer("✅ Оплата получена. Спасибо!")
        if isinstance(cb.message, Message):
            await cb.message.edit_text(invoice_card(invoices.get(invoice.code) or invoice))
    elif status == CANCELED:
        await cb.answer("Платёж отменён. Можно попробовать снова.", show_alert=True)
        if isinstance(cb.message, Message):
            await cb.message.edit_text(invoice_card(invoice), reply_markup=_pay_button(invoice.code))
    else:
        await cb.answer("Оплата ещё не поступила. Если уже оплатили, подождите пару минут: "
                        "бот сам напишет, когда деньги придут.", show_alert=True)
