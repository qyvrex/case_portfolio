"""Заявки: хранилище, бриф «Хочу такой же», переписка клиента, ответ, статусы и счёт из заявки."""
from datetime import datetime, timezone

import pytest
from aiogram.methods import CopyMessage, SendMessage, SetMessageReaction

from bot.handlers.brief import BUDGETS, DEADLINES, BriefCb
from bot.handlers.orders import default_description
from bot.keyboards import CONTACT_CB, BriefStart
from bot.orders import BOT, DONE, NEW, OPEN_STATUSES, REJECTED, SITE, WORK, NewOrder, OrderStore
from bot.orders_ui import OrderCb
from tests.conftest import ADMIN, CLIENT, CONTENT, press, send

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def orders_of(env) -> OrderStore:
    return env[1]["orders"]


def sent_to(session, chat_id: int) -> list[SendMessage]:
    return [c for c in session.calls if isinstance(c, SendMessage) and c.chat_id == chat_id]


def make_order(env, client_id: int | None = CLIENT.id):
    return orders_of(env).create(NewOrder(source=BOT, client_name="Client", client_id=client_id,
                                          service="Бот-магазин"), NOW)


# ---------- хранилище ----------

def test_store_creates_numbered_orders_and_finds_open_one(tmp_path):
    store = OrderStore(tmp_path / "o.db")
    first = store.create(NewOrder(source=SITE, client_name="Анна", contact="@anna"), NOW)
    second = store.create(NewOrder(source=BOT, client_name="Client", client_id=42), NOW)
    assert (first.id, second.id) == (1, 2) and first.status == NEW and first.created_at == NOW
    assert store.latest_open_for_client(42) == second
    store.set_status(second.id, REJECTED, NOW)
    assert store.latest_open_for_client(42) is None
    assert [o.id for o in store.by_status(OPEN_STATUSES)] == [1]
    store.close()


def test_store_allows_only_valid_status_changes(tmp_path):
    store = OrderStore(tmp_path / "o.db")
    order = store.create(NewOrder(source=SITE, client_name="Анна"), NOW)
    with pytest.raises(ValueError):
        store.set_status(order.id, DONE, NOW)        # из «новой» сразу в «готово» нельзя
    assert store.set_status(order.id, WORK, NOW).status == WORK
    assert store.set_status(order.id, DONE, NOW).status == DONE
    assert store.set_status(order.id, WORK, NOW).status == WORK   # вернуть в работу можно
    with pytest.raises(ValueError):
        store.set_status(999, WORK, NOW)
    store.close()


# ---------- бриф ----------

def test_brief_collects_answers_and_sends_owner_a_card(env):
    services = CONTENT.section("services")
    item = services.items[0]
    press(env, CLIENT, BriefStart(section=services.id, item=item.id).pack())
    send(env, CLIENT, "Барбершоп в Гродно")
    send(env, CLIENT, "Запись к трём мастерам с напоминаниями")
    press(env, CLIENT, BriefCb(step="budget", value=1).pack())
    session = press(env, CLIENT, BriefCb(step="deadline", value=2).pack())

    [order] = orders_of(env).by_status(OPEN_STATUSES)
    assert order.service == item.title and order.business == "Барбершоп в Гродно"
    assert order.message.startswith("Запись к трём") and order.client_id == CLIENT.id
    assert order.budget == BUDGETS[1] and order.deadline == DEADLINES[2] and order.contact == "@client"
    [card] = sent_to(session, ADMIN.id)
    assert f"Заявка #{order.id}" in card.text and card.reply_markup is not None
    assert any(f"#{order.id}" in m.text for m in sent_to(session, CLIENT.id))


def test_brief_asks_again_on_empty_answer_and_start_leaves_it(env):
    services = CONTENT.section("services")
    press(env, CLIENT, BriefStart(section=services.id, item=services.items[0].id).pack())
    texts = send(env, CLIENT, "x").texts()                     # слишком коротко
    assert any("текстом" in t for t in texts)
    send(env, CLIENT, "/start")                                # /start выводит из брифа
    send(env, CLIENT, "Просто вопрос про цены")                # теперь это обычное сообщение
    [order] = orders_of(env).by_status(OPEN_STATUSES)
    assert order.message == "Просто вопрос про цены" and order.business == ""


# ---------- сообщения клиента ----------

def test_free_message_creates_order_and_next_one_is_attached(env):
    session = send(env, CLIENT, "Здравствуйте, сколько стоит бот для записи?")
    [order] = orders_of(env).by_status(OPEN_STATUSES)
    assert any(f"заявка #{order.id}" in m.text for m in sent_to(session, CLIENT.id))
    assert any(f"Заявка #{order.id}" in m.text for m in sent_to(session, ADMIN.id))

    session = send(env, CLIENT, "И ещё: нужна оплата картой")
    assert len(orders_of(env).by_status(OPEN_STATUSES)) == 1           # новая заявка не создалась
    [followup] = sent_to(session, ADMIN.id)[-1:]
    assert f"по заявке #{order.id}" in followup.text and "оплата картой" in followup.text
    assert any(isinstance(c, SetMessageReaction) for c in session.calls)


def test_contact_button_message_becomes_order(env):
    press(env, CLIENT, CONTACT_CB)
    session = send(env, CLIENT, "Нужен лендинг для кофейни")
    [order] = orders_of(env).by_status(OPEN_STATUSES)
    assert order.message == "Нужен лендинг для кофейни"
    assert any(f"Заявка #{order.id}" in m.text for m in sent_to(session, ADMIN.id))


def test_owner_messages_are_not_turned_into_orders(env):
    send(env, ADMIN, "просто заметка себе")
    assert orders_of(env).by_status(OPEN_STATUSES) == []


# ---------- владелец ----------

def test_owner_sees_active_orders_list(env):
    order = make_order(env)
    [shown] = sent_to(send(env, ADMIN, "/orders"), ADMIN.id)
    buttons = [b.callback_data for row in shown.reply_markup.inline_keyboard for b in row]
    assert OrderCb(action="show", id=order.id).pack() in buttons


def test_owner_changes_status_but_client_cannot(env):
    order = make_order(env)
    press(env, CLIENT, OrderCb(action=WORK, id=order.id).pack())
    assert orders_of(env).get(order.id).status == NEW
    press(env, ADMIN, OrderCb(action=WORK, id=order.id).pack())
    assert orders_of(env).get(order.id).status == WORK


def test_owner_replies_to_client_from_bot(env):
    order = make_order(env)
    press(env, ADMIN, OrderCb(action="reply", id=order.id).pack())
    session = send(env, ADMIN, "Здравствуйте! Сделаю за 2 недели, <b>15 000</b>")
    [reply] = sent_to(session, CLIENT.id)
    assert f"заявке #{order.id}" in reply.text and "&lt;b&gt;15 000&lt;/b&gt;" in reply.text
    # следующее сообщение владельца — уже не ответ клиенту
    before = len(session.calls)
    session = send(env, ADMIN, "заметка")
    new_calls = session.calls[before:]
    assert not any(isinstance(c, (SendMessage, CopyMessage)) and c.chat_id == CLIENT.id for c in new_calls)


def test_invoice_from_order_goes_straight_to_client(env):
    order = make_order(env)
    press(env, ADMIN, OrderCb(action="invoice", id=order.id).pack())
    session = send(env, ADMIN, "7500")
    [invoice] = env[2].recent()
    assert invoice.description == default_description(order) and str(invoice.amount) == "7500"
    [to_client] = sent_to(session, CLIENT.id)
    assert "7 500 ₽" in to_client.text and to_client.reply_markup is not None
    assert orders_of(env).get(order.id).invoice_code == invoice.code


def test_invoice_for_site_order_gives_owner_a_link_and_bad_amount_asks_again(env):
    order = make_order(env, client_id=None)
    press(env, ADMIN, OrderCb(action="invoice", id=order.id).pack())
    texts = send(env, ADMIN, "много").texts()
    assert any("не число" in t for t in texts) and env[2].recent() == []
    texts = send(env, ADMIN, "15000 Предоплата 50%").texts()
    [invoice] = env[2].recent()
    assert invoice.description == "Предоплата 50%"
    assert any(f"start=pay_{invoice.code}" in t for t in texts)
