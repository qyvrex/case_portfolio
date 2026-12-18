"""Фоновая проверка оплат: раз в WATCH_INTERVAL спрашивает Platega о статусе неоплаченных платежей.

Так бот узнаёт об оплате без callback-адреса: на сервере не нужно открывать порт. Клиент
может и сам нажать «Я оплатил, проверить», результат обрабатывается одинаково (payments.settle).
"""
import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from aiogram import Bot

from bot.config import Settings
from bot.invoices import EXPIRED, InvoiceStore
from bot.payments import settle
from bot.platega import Platega, PlategaError

log = logging.getLogger(__name__)

WATCH_INTERVAL = 30          # секунд между проверками
# форма живёт 15 минут, но СБП и ЕРИП иногда подтверждают с задержкой; после 2 часов платёж больше не ждём
GIVE_UP_AFTER = timedelta(hours=2)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def check_pending(bot: Bot, store: InvoiceStore, platega: Platega, settings: Settings,
                        now: datetime) -> int:
    """Один проход по неоплаченным платежам. Возвращает, сколько платежей сменили статус."""
    changed = 0
    for payment in store.pending_payments():
        try:
            status = await platega.status(payment.tx_id)
        except PlategaError as e:
            log.warning("Не удалось проверить платёж %s: %s", payment.tx_id, e)
            continue
        if await settle(bot, store, settings, payment, status, now):
            changed += 1
        elif now - payment.created_at > GIVE_UP_AFTER:
            store.finish_payment(payment.tx_id, EXPIRED, now)
            changed += 1
    return changed


async def watch_payments(bot: Bot, store: InvoiceStore, platega: Platega, settings: Settings,
                         clock: Callable[[], datetime] = _utcnow) -> None:
    """Бесконечный цикл; останавливается отменой задачи при выключении бота."""
    while True:
        try:
            await check_pending(bot, store, platega, settings, clock())
        except Exception:
            # цикл не должен умирать из-за одной ошибки, иначе оплаты перестанут замечаться
            log.exception("Ошибка при проверке оплат")
        await asyncio.sleep(WATCH_INTERVAL)
