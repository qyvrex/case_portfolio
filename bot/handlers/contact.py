"""«Написать мне»: пользователь пишет сообщение, бот пересылает его владельцу (ADMIN_ID)."""
import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, User

from bot.config import Settings
from bot.content import Content
from bot.keyboards import CONTACT_CB, back_to_main, main_menu
from bot.screen import edit_screen, send_screen

router = Router(name="contact")
log = logging.getLogger(__name__)


class ContactForm(StatesGroup):
    waiting_message = State()


def _admin_header(user: User | None) -> str:
    """Шапка заявки для владельца: имя (кликабельное), @username и id."""
    if user is None:
        return "📩 <b>Новая заявка из портфолио</b>\n👤 неизвестный отправитель"
    name = html.escape(user.full_name)
    username = f" · @{user.username}" if user.username else ""
    return (
        "📩 <b>Новая заявка из портфолио</b>\n"
        f'👤 <a href="tg://user?id={user.id}">{name}</a>{username}\n'
        f"🆔 <code>{user.id}</code>"
    )


@router.callback_query(F.data == CONTACT_CB)
async def ask_message(cb: CallbackQuery, content: Content, state: FSMContext) -> None:
    await state.set_state(ContactForm.waiting_message)
    await edit_screen(cb, content, content.contact_prompt, back_to_main(content))


@router.message(ContactForm.waiting_message)
async def receive_message(message: Message, bot: Bot, content: Content,
                          settings: Settings, state: FSMContext) -> None:
    await state.clear()
    if settings.admin_id:
        try:
            await bot.send_message(settings.admin_id, _admin_header(message.from_user))
            await message.forward(settings.admin_id)
        except TelegramAPIError:
            log.exception("Не удалось переслать заявку владельцу (ADMIN_ID=%s)", settings.admin_id)
    else:
        log.warning("ADMIN_ID не задан: заявка от %s никуда не переслана", message.chat.id)
    await send_screen(bot, message.chat.id, content, content.contact_thanks, main_menu(content))
