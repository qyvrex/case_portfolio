from aiogram import Bot, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.content import Content
from bot.keyboards import main_menu
from bot.screen import send_screen

router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot, content: Content, state: FSMContext) -> None:
    await state.clear()
    await send_screen(bot, message.chat.id, content, content.greeting, main_menu(content))
