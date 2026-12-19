"""«Написать мне»: пользователь пишет сообщение, оно становится заявкой и приходит владельцу карточкой."""
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot.config import Settings
from bot.content import Content
from bot.handlers.inbox import client_message_to_owner
from bot.keyboards import CONTACT_CB, back_to_main, main_menu
from bot.orders import OrderStore
from bot.screen import edit_screen, send_screen

router = Router(name="contact")


class ContactForm(StatesGroup):
    waiting_message = State()


@router.callback_query(F.data == CONTACT_CB)
async def ask_message(cb: CallbackQuery, content: Content, state: FSMContext) -> None:
    await state.set_state(ContactForm.waiting_message)
    await edit_screen(cb, content, content.contact_prompt, back_to_main(content))


@router.message(ContactForm.waiting_message)
async def receive_message(message: Message, bot: Bot, content: Content, settings: Settings,
                          orders: OrderStore, state: FSMContext) -> None:
    await state.clear()
    if message.from_user is not None:
        await client_message_to_owner(bot, settings, orders, message, new_order=True)
    await send_screen(bot, message.chat.id, content, content.contact_thanks, main_menu(content))
