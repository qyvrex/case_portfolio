"""Общие фильтры хендлеров."""
from aiogram.filters import Filter
from aiogram.types import CallbackQuery, Message

from bot.config import Settings


def is_admin(user_id: int | None, settings: Settings) -> bool:
    return bool(settings.admin_id) and user_id == settings.admin_id


class IsAdmin(Filter):
    """Пропускает только владельца бота (ADMIN_ID): и сообщения, и нажатия кнопок."""

    async def __call__(self, event: Message | CallbackQuery, settings: Settings) -> bool:
        user = event.from_user
        return user is not None and is_admin(user.id, settings)
