"""Клиент Platega (https://docs.platega.io): создать платёж и узнать его статус.

Ключи (X-MerchantId и X-Secret) живут только на сервере, в .env. Клиенту уходит лишь ссылка на форму оплаты.
"""
import asyncio
import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import aiohttp

log = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)


class PlategaError(Exception):
    """Platega недоступна или ответила ошибкой."""


@dataclass(frozen=True)
class CreatedPayment:
    tx_id: str
    url: str


@dataclass(frozen=True)
class Payer:
    telegram_id: int
    name: str


def payer_email(telegram_id: int) -> str:
    """Platega требует постоянный email покупателя. Для Telegram-ботов её документация
    предписывает формат {telegram_id}@telegram.org."""
    return f"{telegram_id}@telegram.org"


class Platega:
    def __init__(self, merchant_id: str, secret: str, base_url: str) -> None:
        self._headers = {"X-MerchantId": merchant_id, "X-Secret": secret}
        self._base_url = base_url.rstrip("/")

    async def create(self, *, amount: Decimal, currency: str, description: str, payload: str,
                     payer: Payer, return_url: str, failed_url: str) -> CreatedPayment:
        """Платёж без заданного метода: карту, СБП, ЕРИП или крипту клиент выбирает на форме."""
        body = {
            "paymentDetails": {"amount": float(amount), "currency": currency},
            "description": description,
            "return": return_url,
            "failedUrl": failed_url,
            "payload": payload,
            "metadata": {
                "userId": str(payer.telegram_id),
                "userName": payer.name,
                "user_email": payer_email(payer.telegram_id),
            },
        }
        data = await self._request("POST", "/v2/transaction/process", body)
        tx_id, url = data.get("transactionId"), data.get("url") or data.get("redirect")
        if not isinstance(tx_id, str) or not isinstance(url, str) or not url.startswith("https://"):
            raise PlategaError(f"Platega не вернула ссылку на оплату: {data}")
        return CreatedPayment(tx_id=tx_id, url=url)

    async def status(self, tx_id: str) -> str:
        """PENDING, CONFIRMED, CANCELED и т.д. (в верхнем регистре)."""
        uuid.UUID(tx_id)  # id попадает в путь запроса: пропускаем только UUID
        data = await self._request("GET", f"/transaction/{tx_id}")
        status = data.get("status")
        if not isinstance(status, str):
            raise PlategaError(f"Platega не вернула статус платежа {tx_id}: {data}")
        return status.upper()

    async def _request(self, method: str, path: str, body: dict | None = None) -> dict[str, Any]:
        try:
            async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
                async with session.request(method, self._base_url + path, json=body,
                                           headers=self._headers) as resp:
                    try:
                        data = await resp.json(content_type=None)
                    except ValueError:
                        data = None
                    if resp.status != 200 or not isinstance(data, dict):
                        # traceId из ответа об ошибке нужен поддержке Platega
                        detail = data if isinstance(data, dict) else "не JSON"
                        raise PlategaError(f"{method} {path}: HTTP {resp.status}, {detail}")
                    return data
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PlategaError(f"{method} {path}: сеть недоступна ({e!r})") from e
