"""Логика счетов: разбор /invoice, тексты, выдача ссылки Platega и закрытие оплаченного платежа.

Хендлеры (bot/handlers/payments.py) и фоновая проверка (bot/payments_watch.py) зовут отсюда,
поэтому «оплачено» обрабатывается одинаково, кто бы его ни заметил первым.
"""
import html
import logging
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from bot.config import Settings
from bot.invoices import CANCELED, CONFIRMED, FINAL_STATUSES, Invoice, InvoiceStore, Payment
from bot.platega import Payer, Platega

log = logging.getLogger(__name__)

MIN_AMOUNT = Decimal("1")
MAX_AMOUNT = Decimal("1000000")
MIN_DESCRIPTION, MAX_DESCRIPTION = 3, 120
# форма Platega живёт 15 минут; ссылку старше 14 минут клиенту уже не отдаём
LINK_TTL = timedelta(minutes=14)
DEEP_LINK_PREFIX = "pay_"
CURRENCY_SIGNS = {"RUB": "₽", "BYN": "Br", "USD": "$", "EUR": "€"}

INVOICE_USAGE = (
    "Формат: <code>/invoice сумма описание</code>\n"
    "Например: <code>/invoice 15000 Предоплата за бота записи</code>"
)


def parse_invoice_args(args: str | None) -> tuple[Decimal, str]:
    """«15000 Предоплата за бота» → (Decimal('15000'), 'Предоплата за бота'). Ошибка = ValueError с текстом для владельца."""
    parts = (args or "").strip().split(maxsplit=1)
    if len(parts) < 2:
        raise ValueError(INVOICE_USAGE)
    raw_amount, description = parts[0].replace(",", "."), parts[1].strip()
    try:
        amount = Decimal(raw_amount)
    except InvalidOperation:
        raise ValueError(f"Сумма «{html.escape(parts[0])}» не число.\n{INVOICE_USAGE}") from None
    if not amount.is_finite() or not MIN_AMOUNT <= amount <= MAX_AMOUNT:
        raise ValueError(f"Сумма должна быть от {MIN_AMOUNT} до {MAX_AMOUNT}.")
    if amount != amount.quantize(Decimal("0.01")):
        raise ValueError("Не больше двух знаков после запятой.")
    if not MIN_DESCRIPTION <= len(description) <= MAX_DESCRIPTION:
        raise ValueError(f"Описание: от {MIN_DESCRIPTION} до {MAX_DESCRIPTION} символов.")
    return amount, description


def money(amount: Decimal, currency: str) -> str:
    """Decimal('15000') → «15 000 ₽», Decimal('99.5') → «99,50 ₽»."""
    text = f"{amount:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00")
    return f"{text} {CURRENCY_SIGNS.get(currency, currency)}"


def pay_link(bot_username: str, code: str) -> str:
    return f"https://t.me/{bot_username}?start={DEEP_LINK_PREFIX}{code}"


def invoice_card(invoice: Invoice) -> str:
    """Что видит клиент, открыв ссылку на счёт."""
    head = (f"🧾 <b>Счёт на оплату</b>\n\n{html.escape(invoice.description)}\n"
            f"К оплате: <b>{money(invoice.amount, invoice.currency)}</b>")
    if invoice.is_paid:
        return f"{head}\n\n✅ Счёт оплачен. Спасибо!"
    return (f"{head}\n\nСпособ выберете на странице оплаты: банковская карта, СБП, ЕРИП, "
            "Белкарт или криптовалюта (что включено в кассе).")


def admin_created_text(invoice: Invoice) -> str:
    return (f"🧾 Счёт <code>{invoice.code}</code> создан: "
            f"{money(invoice.amount, invoice.currency)}, {html.escape(invoice.description)}\n\n"
            "Перешли клиенту сообщение ниже. Когда он оплатит, я напишу.")


def client_forward_text(invoice: Invoice, link: str) -> str:
    """Отдельное сообщение, которое владелец пересылает клиенту как есть."""
    return (f"Счёт на оплату: <b>{money(invoice.amount, invoice.currency)}</b>\n"
            f"{html.escape(invoice.description)}\n\nОплатить: {link}")


def invoices_list_text(invoices: list[Invoice]) -> str:
    if not invoices:
        return "Счетов пока нет. Создать: <code>/invoice 15000 Описание</code>"
    lines = ["<b>Последние счета</b>"]
    for inv in invoices:
        mark = "✅" if inv.is_paid else "⏳"
        lines.append(f"{mark} {inv.created_at:%d.%m} · {money(inv.amount, inv.currency)} · "
                     f"{html.escape(inv.description)} · <code>{inv.code}</code>")
    return "\n".join(lines)


async def payment_for(store: InvoiceStore, platega: Platega, settings: Settings,
                      invoice: Invoice, payer: Payer, now: datetime) -> Payment:
    """Ссылка на форму оплаты: свежая из базы, иначе новый платёж в Platega.
    Повторное нажатие «Оплатить» не плодит платежи в кассе."""
    fresh = store.open_payment(invoice.code, payer.telegram_id, since=now - LINK_TTL)
    if fresh is not None:
        return fresh
    created = await platega.create(
        amount=invoice.amount, currency=invoice.currency, description=invoice.description,
        payload=f"{invoice.code}:{payer.telegram_id}", payer=payer,
        return_url=settings.pay_success_url, failed_url=settings.pay_fail_url,
    )
    return store.add_payment(created.tx_id, invoice.code, payer.telegram_id, created.url, now)


async def settle(bot: Bot, store: InvoiceStore, settings: Settings, payment: Payment,
                 status: str, now: datetime) -> bool:
    """Применяет финальный статус платежа. При первой оплате пишет клиенту и владельцу.
    True, если статус платежа изменился."""
    if status not in FINAL_STATUSES or not store.finish_payment(payment.tx_id, status, now):
        return False
    if status == CONFIRMED:
        invoice = store.get(payment.code)
        assert invoice is not None, "платёж без счёта"
        await _notify(bot, payment.payer_id,
                      f"✅ Оплата получена: {money(invoice.amount, invoice.currency)}. Спасибо!")
        if settings.admin_id:
            await _notify(bot, settings.admin_id,
                          f"💰 <b>Оплачен счёт</b> <code>{invoice.code}</code>\n"
                          f"{money(invoice.amount, invoice.currency)} · {html.escape(invoice.description)}\n"
                          f'👤 <a href="tg://user?id={payment.payer_id}">клиент</a> '
                          f"<code>{payment.payer_id}</code>")
    elif status == CANCELED:
        log.info("Платёж %s по счёту %s отменён", payment.tx_id, payment.code)
    return True


async def _notify(bot: Bot, chat_id: int, text: str) -> None:
    try:
        await bot.send_message(chat_id, text)
    except TelegramAPIError:
        log.exception("Не удалось отправить уведомление об оплате в чат %s", chat_id)
