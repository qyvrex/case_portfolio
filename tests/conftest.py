"""Общие заглушки Telegram и диспетчер с настоящими роутерами для тестов через aiogram."""
import asyncio
from datetime import datetime
from pathlib import Path

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import GetMe, SendMessage, SendPhoto, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot.config import Settings
from bot.content import load_content
from bot.handlers import ROUTERS
from bot.invoices import InvoiceStore
from bot.orders import OrderStore

ROOT = Path(__file__).resolve().parent.parent
CONTENT = load_content(ROOT / "content.yaml")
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


@pytest.fixture(scope="session")
def dispatcher():
    # роутеры — модульные объекты, к диспетчеру их можно подключить один раз
    dp = Dispatcher(settings=Settings(bot_token="1:x", admin_id=ADMIN.id),  # type: ignore[arg-type]
                    content=CONTENT, platega=None)
    dp.include_routers(*ROUTERS)
    return dp


@pytest.fixture
def env(dispatcher, tmp_path):
    store = InvoiceStore(tmp_path / "invoices.db")
    orders = OrderStore(tmp_path / "orders.db")
    dispatcher["invoices"], dispatcher["orders"] = store, orders
    dispatcher.fsm.storage = MemoryStorage()   # состояние брифа и ответов не переходит между тестами
    session = FakeSession()
    yield Bot("1:x", session=session), dispatcher, store, session
    store.close()
    orders.close()


def send(env, user: User, text: str) -> FakeSession:
    bot, dp, _, session = env
    msg = Message(message_id=1, date=datetime.now(), chat=Chat(id=user.id, type="private"),
                  from_user=user, text=text)
    asyncio.run(dp.feed_update(bot, Update(update_id=1, message=msg)))
    return session



def press(env, user: User, data: str) -> FakeSession:
    """Нажатие инлайн-кнопки с callback_data=data."""
    bot, dp, _, session = env
    msg = Message(message_id=1, date=datetime.now(), chat=Chat(id=user.id, type="private"), text="…")
    cb = CallbackQuery(id="1", from_user=user, chat_instance="1", data=data, message=msg)
    asyncio.run(dp.feed_update(bot, Update(update_id=1, callback_query=cb)))
    return session
