"""Бриф «Хочу такой же»: 4 коротких вопроса вместо «здравствуйте», на выходе готовая заявка владельцу.

1. Чем занимаетесь (текст)  2. Что должен уметь (текст)  3. Бюджет (кнопки)  4. Сроки (кнопки)
"""
import html
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Settings
from bot.content import Content
from bot.keyboards import BriefStart, main_menu
from bot.orders import BOT, NewOrder, OrderStore
from bot.orders_ui import send_card
from bot.screen import send_screen

router = Router(name="brief")

BUDGETS = ("до 10 000 ₽", "10–25 тыс. ₽", "25–50 тыс. ₽", "больше 50 тыс. ₽", "пока не знаю")
DEADLINES = ("срочно, за неделю", "2–4 недели", "не горит")
TEXT_LIMITS = (2, 1000)

INTRO = ("<b>💬 {service}</b>\n\nЧетыре коротких вопроса, чтобы я сразу назвал цену и срок. "
         "Займёт минуту.")
ASK_BUSINESS = "<b>1 из 4.</b> Чем вы занимаетесь?\n<i>Например: барбершоп, магазин одежды, онлайн-школа</i>"
ASK_TASK = ("<b>2 из 4.</b> Что должен уметь бот или сайт?\n"
            "<i>Например: записывать клиентов к мастерам и напоминать о визите</i>")
ASK_BUDGET = "<b>3 из 4.</b> На какой бюджет ориентируетесь?"
ASK_DEADLINE = "<b>4 из 4.</b> Когда нужно запустить?"
NEED_TEXT = "Напишите ответ текстом, от {low} до {high} символов 🙂"
DONE_TEXT = ("✅ <b>Заявка #{id} отправлена!</b>\n\n"
             "Отвечу прямо здесь, в этом чате, обычно в течение дня. "
             "Если захотите что-то добавить, просто напишите сюда.")
CANCELED = "Ок, бриф отменён."


class Brief(StatesGroup):
    business = State()
    task = State()
    budget = State()
    deadline = State()


class BriefCb(CallbackData, prefix="brq"):
    step: str     # budget, deadline, cancel
    value: int = 0


def _cancel_row() -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton(text="✖️ Отменить", callback_data=BriefCb(step="cancel").pack())]


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[_cancel_row()])


def _choices_kb(step: str, options: tuple[str, ...]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=text, callback_data=BriefCb(step=step, value=i).pack())]
            for i, text in enumerate(options)]
    return InlineKeyboardMarkup(inline_keyboard=[*rows, _cancel_row()])


def _service_title(content: Content, start: BriefStart) -> str:
    section = content.section(start.section)
    item = next((i for i in section.items if i.id == start.item), None) if section else None
    return item.title if item else "Новый проект"


def _text_answer(message: Message) -> str | None:
    text = (message.text or "").strip()
    low, high = TEXT_LIMITS
    return text if low <= len(text) <= high and not text.startswith("/") else None


@router.callback_query(BriefStart.filter())
async def start_brief(cb: CallbackQuery, callback_data: BriefStart, content: Content,
                      state: FSMContext) -> None:
    service = _service_title(content, callback_data)
    await state.clear()
    await state.set_state(Brief.business)
    await state.update_data(service=service)
    await cb.answer()
    if isinstance(cb.message, Message):
        await cb.message.answer(INTRO.format(service=html.escape(service)))
        await cb.message.answer(ASK_BUSINESS, reply_markup=_cancel_kb())


@router.message(Brief.business)
async def got_business(message: Message, state: FSMContext) -> None:
    answer = _text_answer(message)
    if answer is None:
        await message.answer(NEED_TEXT.format(low=TEXT_LIMITS[0], high=TEXT_LIMITS[1]))
        return
    await state.update_data(business=answer)
    await state.set_state(Brief.task)
    await message.answer(ASK_TASK, reply_markup=_cancel_kb())


@router.message(Brief.task)
async def got_task(message: Message, state: FSMContext) -> None:
    answer = _text_answer(message)
    if answer is None:
        await message.answer(NEED_TEXT.format(low=TEXT_LIMITS[0], high=TEXT_LIMITS[1]))
        return
    await state.update_data(task=answer)
    await state.set_state(Brief.budget)
    await message.answer(ASK_BUDGET, reply_markup=_choices_kb("budget", BUDGETS))


@router.message(Brief.budget, Brief.deadline)
async def expects_button(message: Message) -> None:
    await message.answer("Выберите вариант кнопкой выше 👆")


@router.callback_query(BriefCb.filter(F.step == "budget"), Brief.budget)
async def got_budget(cb: CallbackQuery, callback_data: BriefCb, state: FSMContext) -> None:
    if not 0 <= callback_data.value < len(BUDGETS):
        await cb.answer()
        return
    await state.update_data(budget=BUDGETS[callback_data.value])
    await state.set_state(Brief.deadline)
    await cb.answer()
    if isinstance(cb.message, Message):
        await cb.message.edit_text(f"{ASK_BUDGET}\n👉 {BUDGETS[callback_data.value]}")
        await cb.message.answer(ASK_DEADLINE, reply_markup=_choices_kb("deadline", DEADLINES))


@router.callback_query(BriefCb.filter(F.step == "deadline"), Brief.deadline)
async def got_deadline(cb: CallbackQuery, callback_data: BriefCb, bot: Bot, settings: Settings,
                       orders: OrderStore, state: FSMContext) -> None:
    if not 0 <= callback_data.value < len(DEADLINES):
        await cb.answer()
        return
    data = await state.get_data()
    await state.clear()
    user = cb.from_user
    order = orders.create(NewOrder(
        source=BOT, client_id=user.id, client_name=user.full_name,
        contact=f"@{user.username}" if user.username else "",
        service=data.get("service", ""), business=data.get("business", ""),
        budget=data.get("budget", ""), deadline=DEADLINES[callback_data.value],
        message=data.get("task", ""),
    ), datetime.now(timezone.utc))
    await send_card(bot, settings.admin_id, order)
    await cb.answer()
    if isinstance(cb.message, Message):
        await cb.message.edit_text(f"{ASK_DEADLINE}\n👉 {DEADLINES[callback_data.value]}")
        await cb.message.answer(DONE_TEXT.format(id=order.id))


@router.callback_query(BriefCb.filter(F.step == "cancel"))
async def cancel_brief(cb: CallbackQuery, bot: Bot, content: Content, state: FSMContext) -> None:
    await state.clear()
    await cb.answer(CANCELED)
    await send_screen(bot, cb.from_user.id, content, content.greeting, main_menu(content))


@router.callback_query(BriefCb.filter())
async def stale_button(cb: CallbackQuery) -> None:
    """Кнопка из старого брифа, который уже отправлен или отменён."""
    await cb.answer("Этот бриф уже закрыт. Начните заново из раздела «Услуги».", show_alert=True)
