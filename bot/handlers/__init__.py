"""Реестр роутеров. Новый модуль с хендлерами = новый файл здесь + строчка в ROUTERS."""
from aiogram import Router

from bot.handlers import contact, navigation, start

ROUTERS: list[Router] = [start.router, navigation.router, contact.router]
