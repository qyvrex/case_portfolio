"""Команды счетов через настоящий диспетчер aiogram: фильтр владельца и ссылка /start pay_<код>."""
from datetime import datetime
from decimal import Decimal

from aiogram.methods import SendMessage

from tests.conftest import ADMIN, CLIENT, send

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
