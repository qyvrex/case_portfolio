from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.content import Content
from bot.keyboards import main_menu

router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(message: Message, content: Content, state: FSMContext) -> None:
    await state.clear()
    await message.answer(content.greeting, reply_markup=main_menu(content))
