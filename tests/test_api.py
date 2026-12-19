"""API формы заказа: настоящий aiohttp-сервер в памяти, вместо Telegram бот-заглушка."""
import asyncio
from pathlib import Path

import pytest
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendMessage
from aiohttp.test_utils import TestClient, TestServer

from bot import api
from bot.config import Settings
from bot.content import load_content

ROOT = Path(__file__).resolve().parent.parent
CONTENT = load_content(ROOT / "content.yaml")
SITE = "https://qyvrex.github.io"
ADMIN = 1
GOOD = {"name": "Анна", "contact": "@anna", "service": "leads",
        "message": "Нужен бот для записи в салон красоты"}


class FakeBot:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[int, str]] = []
        self.fail = fail

    async def send_message(self, chat_id: int, text: str) -> None:
        if self.fail:
            raise TelegramNetworkError(method=SendMessage(chat_id=chat_id, text=text), message="down")
        self.sent.append((chat_id, text))


def settings(admin_id: int | None = ADMIN) -> Settings:
    return Settings(bot_token="1:x", admin_id=admin_id)  # type: ignore[arg-type]


def call(requests, bot: FakeBot | None = None, cfg: Settings | None = None):
    """Поднимает API, выполняет запросы через requests(client) и возвращает результат."""
    async def scenario():
        app = api.build_app(cfg or settings(), CONTENT, bot or FakeBot())  # type: ignore[arg-type]
        async with TestClient(TestServer(app)) as client:
            return await requests(client)
    return asyncio.run(scenario())


async def post(client: TestClient, body, origin: str = SITE):
    resp = await client.post("/api/order", json=body, headers={"Origin": origin})
    return resp.status, await resp.json()


def test_order_from_site_reaches_owner_escaped():
    bot = FakeBot()
    body = {**GOOD, "name": "<b>Анна</b>"}
    status, data = call(lambda c: post(c, body), bot)
    assert status == 201 and data == {"ok": True, "data": {"status": "sent"}}
    [(chat, text)] = bot.sent
    assert chat == ADMIN
    assert "&lt;b&gt;Анна&lt;/b&gt;" in text and "@anna" in text
    assert "Бот для заявок и записи" in text      # название услуги из content.yaml


def test_other_site_cannot_post():
    bot = FakeBot()
    status, data = call(lambda c: post(c, GOOD, origin="https://evil.example"), bot)
    assert status == 403 and not data["ok"] and bot.sent == []


def test_preflight_allows_only_our_site():
    async def requests(client):
        good = await client.options("/api/order", headers={"Origin": SITE})
        bad = await client.options("/api/order", headers={"Origin": "https://evil.example"})
        return good.status, good.headers.get("Access-Control-Allow-Origin"), bad.status
    assert call(requests) == (204, SITE, 403)


@pytest.mark.parametrize("change,error", [
    ({"name": " "}, "обращаться"),
    ({"contact": "x"}, "контакт"),
    ({"message": "мало"}, "задачу"),
    ({"message": "x" * 2001}, "задачу"),
    ({"service": "hack"}, "услугу"),
    ({"name": 5}, "обращаться"),
])
def test_invalid_fields_are_rejected_with_clear_message(change, error):
    bot = FakeBot()
    status, data = call(lambda c: post(c, {**GOOD, **change}), bot)
    assert status == 400 and error in data["error"] and bot.sent == []


def test_other_service_is_allowed():
    bot = FakeBot()
    status, _ = call(lambda c: post(c, {**GOOD, "service": "other"}), bot)
    assert status == 201 and "Другое" in bot.sent[0][1]


def test_honeypot_and_garbage_body_are_rejected():
    bot = FakeBot()

    async def requests(client):
        honeypot = await post(client, {**GOOD, "w": "http://spam"})
        garbage = await client.post("/api/order", data=b"\xff\xfe", headers={"Origin": SITE})
        not_object = await post(client, ["list"])
        return honeypot[0], garbage.status, not_object[0]
    assert call(requests, bot) == (400, 400, 400)
    assert bot.sent == []


def test_too_many_orders_from_one_ip_are_limited():
    async def requests(client):
        return [(await post(client, GOOD))[0] for _ in range(api.ORDERS_PER_HOUR + 1)]
    statuses = call(requests)
    assert statuses[:-1] == [201] * api.ORDERS_PER_HOUR and statuses[-1] == 429


def test_telegram_failure_tells_client_order_was_not_sent():
    status, data = call(lambda c: post(c, GOOD), FakeBot(fail=True))
    assert status == 502 and "Telegram" in data["error"]


def test_without_admin_form_reports_unavailable():
    status, _ = call(lambda c: post(c, GOOD), cfg=settings(admin_id=None))
    assert status == 503


def test_health_and_rate_limiter_window():
    async def requests(client):
        resp = await client.get("/api/health")
        return resp.status
    assert call(requests) == 200
    now = [0.0]
    limiter = api.RateLimiter(1, 60, clock=lambda: now[0])
    assert limiter.allow("ip") and not limiter.allow("ip")
    now[0] = 61
    assert limiter.allow("ip")
