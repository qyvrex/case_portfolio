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
from bot.orders import OPEN_STATUSES, Order, OrderStore
from bot.orders import SITE as SITE_SOURCE

ROOT = Path(__file__).resolve().parent.parent
CONTENT = load_content(ROOT / "content.yaml")
SITE = "https://qyvrex.github.io"
ADMIN = 1
GOOD = {"name": "Анна", "contact": "@anna", "service": "leads",
        "message": "Нужен бот для записи в салон красоты"}


class FakeBot:
    """Заглушка Telegram: первые fails попыток падают, gate позволяет «подвесить» отправку."""

    def __init__(self, fails: int = 0, gate: asyncio.Event | None = None) -> None:
        self.sent: list[tuple[int, str]] = []
        self.fails = fails
        self.attempts = 0
        self.gate = gate

    async def send_message(self, chat_id: int, text: str, **kwargs) -> None:
        self.attempts += 1
        if self.gate:
            await self.gate.wait()
        if self.attempts <= self.fails:
            raise TelegramNetworkError(method=SendMessage(chat_id=chat_id, text=text), message="down")
        self.sent.append((chat_id, text))


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "RETRY_DELAYS", (0, 0, 0))
    monkeypatch.setattr(api, "SHUTDOWN_WAIT", 0.2)
    monkeypatch.chdir(tmp_path)  # data_dir по умолчанию относительный: пишем во временную папку


def settings(admin_id: int | None = ADMIN) -> Settings:
    return Settings(bot_token="1:x", admin_id=admin_id)  # type: ignore[arg-type]


def stored() -> list[Order]:
    store = OrderStore(Path("data") / "orders.db")
    try:
        return store.by_status(OPEN_STATUSES)
    finally:
        store.close()


def call(requests, bot: FakeBot | None = None, cfg: Settings | None = None):
    """Поднимает API, выполняет запросы через requests(client) и возвращает результат."""
    async def scenario():
        orders = OrderStore(Path("data") / "orders.db")
        app = api.build_app(cfg or settings(), CONTENT, bot or FakeBot(), orders)  # type: ignore[arg-type]
        try:
            async with TestClient(TestServer(app)) as client:
                return await requests(client)
        finally:
            orders.close()
    return asyncio.run(scenario())


async def post(client: TestClient, body, origin: str = SITE):
    resp = await client.post("/api/order", json=body, headers={"Origin": origin})
    return resp.status, await resp.json()


def test_order_from_site_reaches_owner_escaped():
    bot = FakeBot()
    body = {**GOOD, "name": "<b>Анна</b>"}
    status, data = call(lambda c: post(c, body), bot)
    assert status == 202 and data == {"ok": True, "data": {"status": "accepted", "id": 1}}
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
    assert status == 202 and "Другое" in bot.sent[0][1]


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
    assert statuses[:-1] == [202] * api.ORDERS_PER_HOUR and statuses[-1] == 429


def test_client_gets_answer_without_waiting_for_telegram():
    bot = FakeBot(gate=asyncio.Event())

    async def requests(client):
        status, _ = await asyncio.wait_for(post(client, GOOD), timeout=1)  # Telegram «завис», а ответ уже есть
        sent_before = list(bot.sent)
        bot.gate.set()
        await asyncio.sleep(0.05)
        return status, sent_before
    status, sent_before = call(requests, bot)
    assert status == 202 and sent_before == []
    assert len(bot.sent) == 1


def test_telegram_failure_is_retried():
    bot = FakeBot(fails=2)
    status, _ = call(lambda c: post(c, GOOD), bot)
    assert status == 202 and bot.attempts == 3 and len(bot.sent) == 1


def test_order_is_stored_even_when_telegram_stays_down():
    bot = FakeBot(fails=99)
    status, _ = call(lambda c: post(c, GOOD), bot)
    assert status == 202 and bot.attempts == 1 + len(api.RETRY_DELAYS) and bot.sent == []
    [saved] = stored()
    assert saved.source == SITE_SOURCE and saved.client_name == "Анна" and saved.contact == "@anna"
    assert "Бот для заявок и записи" in saved.service and saved.client_id is None


def test_order_is_stored_when_bot_stops_mid_delivery():
    bot = FakeBot(gate=asyncio.Event())  # Telegram так и не ответит до остановки
    status, _ = call(lambda c: post(c, GOOD), bot)
    assert status == 202 and bot.sent == []
    assert [o.client_name for o in stored()] == ["Анна"]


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
