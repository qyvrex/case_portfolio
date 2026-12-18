"""Реестр роутеров. Новый модуль с хендлерами = новый файл здесь + строчка в ROUTERS."""
from aiogram import Router

from bot.handlers import contact, navigation, payments, start

# payments раньше start: он перехватывает /start pay_<код>, остальные /start уходят в start
ROUTERS: list[Router] = [payments.router, start.router, navigation.router, contact.router]
