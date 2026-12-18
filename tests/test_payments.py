"""Счета и Platega без сети и Telegram: фейковый сервер Platega на aiohttp и бот-заглушка."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from bot.config import Settings
from bot.handlers import ROUTERS
from bot.handlers import payments as payment_handlers
from bot.invoices import CANCELED, CONFIRMED, EXPIRED, PENDING, InvoiceStore
from bot.payments import (LINK_TTL, invoice_card, money, parse_invoice_args, pay_link, payment_for,
                          settle)
from bot.payments_watch import GIVE_UP_AFTER, check_pending
from bot.platega import Payer, Platega, PlategaError

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
MERCHANT, SECRET = "11111111-1111-1111-1111-111111111111", "test-secret"
TX = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
ADMIN, CLIENT = 1, 42
PAYER = Payer(telegram_id=CLIENT, name="@client")


def settings() -> Settings:
    return Settings(bot_token="1:x", admin_id=ADMIN, platega_merchant_id=MERCHANT,
                    platega_secret=SECRET)  # type: ignore[arg-type]


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str) -> None:
        self.sent.append((chat_id, text))


class FakePlatega:
    """Сервер Platega: принимает только правильные заголовки, статусы платежей задаёт тест."""

    def __init__(self) -> None:
        self.created: list[dict] = []
        self.statuses: dict[str, str] = {}
        self.fail = False
        app = web.Application()
        app.router.add_post("/v2/transaction/process", self.process)
        app.router.add_get("/transaction/{id}", self.status)
        self.server = TestServer(app)

    def _authorized(self, request: web.Request) -> bool:
        return (request.headers.get("X-MerchantId") == MERCHANT
                and request.headers.get("X-Secret") == SECRET)

    async def process(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"code": "Auth:GEN_1001", "message": "Access denied."}, status=401)
        if self.fail:
            return web.Response(status=502, text="bad gateway")
        body = await request.json()
        self.created.append(body)
        tx = TX if len(self.created) == 1 else f"00000000-0000-0000-0000-{len(self.created):012d}"
        self.statuses[tx] = PENDING
        return web.json_response({"transactionId": tx, "status": "PENDING",
                                  "url": f"https://pay.example/?id={tx}", "expiresIn": "00:15:00"})

    async def status(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"code": "Auth:GEN_1001"}, status=401)
        tx = request.match_info["id"]
        return web.json_response({"id": tx, "status": self.statuses.get(tx, "PENDING")})

    def client(self, secret: str = SECRET) -> Platega:
        return Platega(MERCHANT, secret, str(self.server.make_url("")))


def run(coro_fn):
    """Поднимает фейковый Platega, выполняет тест и гасит сервер."""
    async def wrapper():
        fake = FakePlatega()
        await fake.server.start_server()
        try:
            return await coro_fn(fake)
        finally:
            await fake.server.close()
    return asyncio.run(wrapper())


@pytest.fixture
def store(tmp_path):
    s = InvoiceStore(tmp_path / "data" / "invoices.db")
    yield s
    s.close()


# ---------- разбор /invoice и тексты ----------

@pytest.mark.parametrize("args,amount,description", [
    ("15000 Предоплата за бота", Decimal("15000"), "Предоплата за бота"),
    ("99,50 Правки   лендинга", Decimal("99.50"), "Правки   лендинга"),
])
def test_parse_invoice_args_accepts_amount_and_description(args, amount, description):
    assert parse_invoice_args(args) == (amount, description)


@pytest.mark.parametrize("args", [None, "", "15000", "abc Описание", "0 Описание", "-5 Описание",
                                  "2000000 Описание", "10.555 Описание", "NaN Описание", "100 ab"])
def test_parse_invoice_args_rejects_bad_input(args):
    with pytest.raises(ValueError):
        parse_invoice_args(args)


def test_money_formats_thousands_and_kopecks():
    assert money(Decimal("15000"), "RUB") == "15 000 ₽"
    assert money(Decimal("99.5"), "BYN") == "99,50 Br"


def test_invoice_card_escapes_description(store):
    invoice = store.create(Decimal("100"), "RUB", "<b>сайт</b>", NOW)
    assert "&lt;b&gt;сайт&lt;/b&gt;" in invoice_card(invoice)
    assert pay_link("port_qq_bot", invoice.code) == f"https://t.me/port_qq_bot?start=pay_{invoice.code}"


# ---------- хранилище ----------

def test_store_survives_reopen_and_lists_newest_first(tmp_path):
    path = tmp_path / "invoices.db"
    first = InvoiceStore(path)
    old = first.create(Decimal("100"), "RUB", "старый", NOW)
    new = first.create(Decimal("200"), "RUB", "новый", NOW + timedelta(minutes=1))
    first.close()
    second = InvoiceStore(path)
    assert [i.code for i in second.recent()] == [new.code, old.code]
    assert second.get(old.code) == old
    second.close()


def test_confirmed_twice_pays_invoice_once(store):
    invoice = store.create(Decimal("100"), "RUB", "заказ", NOW)
    store.add_payment(TX, invoice.code, CLIENT, "https://pay.example", NOW)
    assert store.finish_payment(TX, CONFIRMED, NOW) is True
    assert store.finish_payment(TX, CONFIRMED, NOW) is False
    paid = store.get(invoice.code)
    assert paid is not None and paid.is_paid and paid.paid_at == NOW


def test_finish_payment_rejects_non_final_status(store):
    with pytest.raises(ValueError):
        store.finish_payment(TX, PENDING, NOW)


# ---------- клиент Platega ----------

def test_create_sends_required_fields_and_returns_link():
    async def scenario(fake: FakePlatega):
        created = await fake.client().create(
            amount=Decimal("15000"), currency="RUB", description="Предоплата", payload="code:42",
            payer=PAYER, return_url="https://ok", failed_url="https://fail")
        return fake, created
    fake, created = run(scenario)
    assert created.tx_id == TX and created.url.startswith("https://pay.example")
    body = fake.created[0]
    assert body["paymentDetails"] == {"amount": 15000.0, "currency": "RUB"}
    assert body["return"] == "https://ok" and body["failedUrl"] == "https://fail"
    assert body["metadata"] == {"userId": "42", "userName": "@client", "user_email": "42@telegram.org"}


def test_wrong_secret_raises_platega_error():
    async def scenario(fake: FakePlatega):
        with pytest.raises(PlategaError, match="401"):
            await fake.client(secret="wrong").status(TX)
    run(scenario)


def test_status_rejects_non_uuid_id():
    async def scenario(fake: FakePlatega):
        with pytest.raises(ValueError):
            await fake.client().status("../admin")
    run(scenario)


def test_unreachable_platega_raises_platega_error():
    client = Platega(MERCHANT, SECRET, "http://127.0.0.1:9")
    with pytest.raises(PlategaError):
        asyncio.run(client.status(TX))


# ---------- сценарий оплаты ----------

def test_repeated_pay_click_reuses_fresh_link_then_creates_new(store):
    invoice = store.create(Decimal("500"), "RUB", "заказ", NOW)

    async def scenario(fake: FakePlatega):
        client = fake.client()
        first = await payment_for(store, client, settings(), invoice, PAYER, NOW)
        again = await payment_for(store, client, settings(), invoice, PAYER, NOW + timedelta(minutes=5))
        later = await payment_for(store, client, settings(), invoice, PAYER,
                                  NOW + LINK_TTL + timedelta(minutes=1))
        return fake, first, again, later
    fake, first, again, later = run(scenario)
    assert again == first
    assert later.tx_id != first.tx_id
    assert len(fake.created) == 2


def test_platega_error_while_creating_saves_nothing(store):
    invoice = store.create(Decimal("500"), "RUB", "заказ", NOW)

    async def scenario(fake: FakePlatega):
        fake.fail = True
        with pytest.raises(PlategaError):
            await payment_for(store, fake.client(), settings(), invoice, PAYER, NOW)
    run(scenario)
    assert store.pending_payments() == []


def test_watcher_notifies_client_and_admin_once(store):
    invoice = store.create(Decimal("15000"), "RUB", "Предоплата", NOW)
    bot = FakeBot()

    async def scenario(fake: FakePlatega):
        client = fake.client()
        payment = await payment_for(store, client, settings(), invoice, PAYER, NOW)
        assert await check_pending(bot, store, client, settings(), NOW) == 0   # ещё не оплачен
        fake.statuses[payment.tx_id] = CONFIRMED
        assert await check_pending(bot, store, client, settings(), NOW) == 1
        assert await check_pending(bot, store, client, settings(), NOW) == 0   # повтора нет
    run(scenario)
    assert store.get(invoice.code).is_paid
    assert [chat for chat, _ in bot.sent] == [CLIENT, ADMIN]
    assert "15 000 ₽" in bot.sent[1][1] and "Предоплата" in bot.sent[1][1]


def test_watcher_gives_up_on_old_pending_payment(store):
    invoice = store.create(Decimal("100"), "RUB", "заказ", NOW)
    store.add_payment(TX, invoice.code, CLIENT, "https://pay.example", NOW)

    async def scenario(fake: FakePlatega):
        fake.statuses[TX] = PENDING
        later = NOW + GIVE_UP_AFTER + timedelta(minutes=1)
        assert await check_pending(FakeBot(), store, fake.client(), settings(), later) == 1
    run(scenario)
    assert store.pending_payments() == []
    assert store.latest_payment(invoice.code, CLIENT).status == EXPIRED


def test_canceled_payment_does_not_notify_or_pay(store):
    invoice = store.create(Decimal("100"), "RUB", "заказ", NOW)
    payment = store.add_payment(TX, invoice.code, CLIENT, "https://pay.example", NOW)
    bot = FakeBot()
    assert asyncio.run(settle(bot, store, settings(), payment, CANCELED, NOW)) is True
    assert bot.sent == [] and not store.get(invoice.code).is_paid


def test_payments_router_comes_before_start_to_catch_pay_links():
    names = [r.name for r in ROUTERS]
    assert names.index(payment_handlers.router.name) < names.index("start")
