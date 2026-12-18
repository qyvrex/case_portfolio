"""Команды счетов через настоящий диспетчер aiogram: фильтр владельца и ссылка /start pay_<код>."""
import asyncio
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import GetMe, SendMessage, SendPhoto, TelegramMethod
from aiogram.types import Chat, Message, Update, User

from bot.config import Settings
from bot.content import load_content
from bot.handlers import ROUTERS
from bot.invoices import InvoiceStore

ROOT = Path(__file__).resolve().parent.parent
ADMIN = User(id=1, is_bot=False, first_name="Owner")
CLIENT = User(id=42, is_bot=False, first_name="Client", username="client")
BOT_USER = User(id=999, is_bot=True, first_name="qyvrex", username="port_qq_bot")


class FakeSession(BaseSession):
    """Вместо Telegram API: запоминает вызовы и отвечает правдоподобно."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod] = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, GetMe):
            return BOT_USER
        return Message(message_id=len(self.calls), date=datetime.now(),
                       chat=Chat(id=getattr(method, "chat_id", 0), type="private"))

    async def stream_content(self, *args, **kwargs):
        yield b""

    async def close(self) -> None:
        pass

    def texts(self) -> list[str]:
        return [c.text if isinstance(c, SendMessage) else c.caption or ""
                for c in self.calls if isinstance(c, (SendMessage, SendPhoto))]


@pytest.fixture(scope="module")
def dispatcher():
    # роутеры — модульные объекты, к диспетчеру их можно подключить один раз
    dp = Dispatcher(settings=Settings(bot_token="1:x", admin_id=ADMIN.id),  # type: ignore[arg-type]
                    content=load_content(ROOT / "content.yaml"), platega=None)
    dp.include_routers(*ROUTERS)
    return dp


@pytest.fixture
def env(dispatcher, tmp_path):
    store = InvoiceStore(tmp_path / "invoices.db")
    dispatcher["invoices"] = store
    session = FakeSession()
    yield Bot("1:x", session=session), dispatcher, store, session
    store.close()


def send(env, user: User, text: str) -> FakeSession:
    bot, dp, _, session = env
    msg = Message(message_id=1, date=datetime.now(), chat=Chat(id=user.id, type="private"),
                  from_user=user, text=text)
    asyncio.run(dp.feed_update(bot, Update(update_id=1, message=msg)))
    return session


def test_owner_creates_invoice_and_gets_forwardable_link(env):
    texts = send(env, ADMIN, "/invoice 15000 Предоплата за бота").texts()
    store = env[2]
    [invoice] = store.recent()
    assert invoice.amount == Decimal("15000") and invoice.description == "Предоплата за бота"
    assert any(f"https://t.me/port_qq_bot?start=pay_{invoice.code}" in t for t in texts)
    assert any("PLATEGA_MERCHANT_ID" in t for t in texts)   # ключей нет — бот предупреждает


def test_stranger_cannot_create_invoices(env):
    send(env, CLIENT, "/invoice 15000 Хочу себе счёт")
    assert env[2].recent() == []


def test_owner_sees_usage_on_bad_invoice_command(env):
    texts = send(env, ADMIN, "/invoice много денег").texts()
    assert any("Формат" in t or "не число" in t for t in texts)


def test_client_opens_pay_link_and_sees_invoice(env):
    store = env[2]
    invoice = store.create(Decimal("15000"), "RUB", "Предоплата", datetime.now())
    session = send(env, CLIENT, f"/start pay_{invoice.code}")
    [shown] = [c for c in session.calls if isinstance(c, SendMessage)]
    assert "15 000 ₽" in shown.text and shown.reply_markup is not None


def test_plain_start_still_shows_main_menu(env):
    session = send(env, CLIENT, "/start")
    assert not any("Счёт" in t for t in session.texts())
    assert session.calls, "главное меню не показано"
