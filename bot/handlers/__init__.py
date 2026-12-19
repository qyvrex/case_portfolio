"""Реестр роутеров. Новый модуль с хендлерами = новый файл здесь + строчка в ROUTERS.

Порядок важен:
- payments раньше start: перехватывает /start pay_<код>, остальные /start уходят в start;
- start и orders раньше brief/contact: /start и команды владельца работают даже посреди брифа;
- inbox последним: ловит всё, что не поймали остальные (сообщения клиента вне меню).
"""
from aiogram import Router

from bot.handlers import brief, contact, inbox, navigation, orders, payments, start

ROUTERS: list[Router] = [payments.router, start.router, orders.router, brief.router,
                         navigation.router, contact.router, inbox.router]
