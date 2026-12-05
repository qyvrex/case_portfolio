"""«Написать мне»: пользователь пишет сообщение, бот пересылает его владельцу (ADMIN_ID)."""
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot.config import Settings
from bot.content import Content
from bot.keyboards import CONTACT_CB, back_to_main, main_menu

router = Router(name="contact")


class ContactForm(StatesGroup):
    waiting_message = State()


@router.callback_query(F.data == CONTACT_CB)
async def ask_message(cb: CallbackQuery, content: Content, state: FSMContext) -> None:
    await state.set_state(ContactForm.waiting_message)
    await cb.message.edit_text(content.contact_prompt, reply_markup=back_to_main(content))
    await cb.answer()


@router.message(ContactForm.waiting_message)
async def receive_message(message: Message, bot: Bot, content: Content,
                          settings: Settings, state: FSMContext) -> None:
    await state.clear()
    if settings.admin_id:
        user = message.from_user
        who = f"@{user.username}" if user and user.username else f"id {user.id if user else '?'}"
        await bot.send_message(settings.admin_id, f"📩 Сообщение из портфолио от {who}:")
        await message.forward(settings.admin_id)
    await message.answer(content.contact_thanks, reply_markup=main_menu(content))
