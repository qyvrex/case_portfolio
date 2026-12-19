# Бот-портфолио (и шаблон для будущих ботов)

Telegram-бот-визитка на **Python 3.11+ и aiogram 3**: обо мне, проекты, навыки, контакты и кнопка «Написать мне», которая пересылает сообщения владельцу. Все тексты лежат в `content.yaml`, поэтому для изменения контента код трогать не нужно.

## Быстрый старт (macOS)

Самый короткий путь: в Терминале `cd ~/Documents/portfolio-bot && bash run.sh`. Первый запуск создаст `.env`: впиши туда токен и запусти команду снова. Нужен Python 3.11+ (`python3 --version`; если старее, поставь с python.org или `brew install python`).

Вручную:


1. Создай бота у [@BotFather](https://t.me/BotFather) (`/newbot`) и получи токен.
2. Установи зависимости:
   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Скопируй `.env.example` в `.env` и впиши `BOT_TOKEN`. Чтобы получать сообщения из «Написать мне», впиши свой `ADMIN_ID` (узнать можно у [@userinfobot](https://t.me/userinfobot)).
4. Замени заглушки `[...]` в `content.yaml` на свои данные.
5. Запусти: `python -m bot`

Через Docker: `docker build -t portfolio-bot . && docker run --env-file .env portfolio-bot`

> `.env` уже в `.gitignore`. Никогда не коммить токен.

## Структура

```
bot/
  __main__.py      точка входа: настройки, Bot, Dispatcher, роутеры
  config.py        настройки из .env (pydantic-settings)
  content.py       загрузка content.yaml в dataclass'ы
  keyboards.py     инлайн-клавиатуры и CallbackData
  screen.py        показ экранов: баннер с подписью или текст
  handlers/
    __init__.py    список ROUTERS: здесь подключаются модули
    start.py       /start
    navigation.py  меню -> раздел -> элемент (строится из YAML)
    contact.py     «Написать мне» (FSM + пересылка админу)
    payments.py    /invoice, /invoices и оплата по ссылке t.me/<бот>?start=pay_<код>
  api.py           HTTP API формы заказа на сайте (POST /api/order -> сообщение владельцу)
  invoices.py      счета и платежи в SQLite (data/invoices.db)
  platega.py       клиент Platega: создать платёж, узнать статус
  payments.py      логика счетов: разбор команды, тексты, «оплачено»
  payments_watch.py фоновая проверка оплат раз в 30 секунд
content.yaml       все тексты и кнопки
assets/banner.png  баннер над каждым экраном
tests/             проверки без Telegram (pytest)
```

Тесты: `pip install -r requirements-dev.txt && python -m pytest`

`settings`, `content`, `invoices` и `platega` передаются в `Dispatcher(...)` и автоматически приходят в любой хендлер как аргументы, если указать их в сигнатуре.

## Как использовать как шаблон

**Поменять контент:** только `content.yaml`. Новый раздел = новый блок в `sections` (`id`, `button`, `text`, опционально `items` с подробными карточками и `links` с кнопками-ссылками). Он сам появится в главном меню.

**Внешний вид:** `banner` — картинка над каждым экраном (убери строку, и бот станет текстовым; с баннером тексты не длиннее 1024 символов, бот проверит это при запуске). `description` и `short_description` — описание в профиле бота, ставится автоматически при запуске. `ui.item_contact_button` — кнопка «Хочу такой же» в карточках.

**Добавить новую функцию** (например, заказ, опрос, оплату):
1. Создай `bot/handlers/my_feature.py` с `router = Router(name="my_feature")` и хендлерами.
2. Добавь `my_feature.router` в `ROUTERS` в `bot/handlers/__init__.py`.
3. Новые настройки добавь полем в `Settings` (`config.py`) и в `.env.example`.

**Новый бот с нуля:** скопируй папку, удали ненужные хендлеры (например, `navigation.py`, если меню не нужно), оставь `config.py`, `__main__.py` и структуру `handlers/`.

## Приём оплаты (Platega)

Владелец (`ADMIN_ID`) выставляет счёт прямо в боте:

```
/invoice 15000 Предоплата за бота записи
```

Бот отвечает двумя сообщениями. Второе пересылаешь клиенту: в нём ссылка `t.me/<бот>?start=pay_<код>`.
Клиент открывает её, жмёт «Оплатить» и попадает на форму Platega, где выбирает способ из включённых в кассе
(сейчас касса крипто-only: USDT и другие монеты). Ссылка на форму живёт 15 минут; если клиент не успел, он открывает счёт
снова и получает новую. `/invoices` показывает последние счета.

Об оплате бот узнаёт сам: раз в 30 секунд спрашивает Platega о статусе неоплаченных платежей
(`GET /transaction/{id}`). Callback-адрес и открытый порт на сервере не нужны. При оплате клиенту
приходит «Оплата получена», владельцу «💰 Оплачен счёт» с суммой. Повторный CONFIRMED не дублирует уведомления.

Настройка: впиши в `.env` `PLATEGA_MERCHANT_ID` и `PLATEGA_SECRET` из личного кабинета Platega
(«Настройки»). Без них бот работает как раньше, а `/invoice` предупреждает, что оплата не подключена.
Валюта счетов: `PLATEGA_CURRENCY` (по умолчанию RUB). Страницы после оплаты: `PAY_SUCCESS_URL` и `PAY_FAIL_URL`.
Счета лежат в `data/invoices.db`; на сервере это папка `/opt/portfolio-bot/data`, она переживает пересборку.

## Заказы с сайта

Форма «Оставьте заявку» на qyvrex.github.io отправляет `POST /api/order` с полями
`name`, `contact`, `service` (id услуги из раздела «Услуги» или `other`) и `message`.
API сразу отвечает `202`, а заявку пересылает владельцу (`ADMIN_ID`) сообщением «🌐 Заказ с сайта»
в фоне, чтобы клиент не ждал Telegram. Если Telegram недоступен, бот повторяет попытку через 3, 15 и 60 секунд.
Если и это не помогло (или бот остановили посреди отправки), заявка дописывается в
`data/undelivered_orders.jsonl`, а в логах появляется ошибка «Заявка с сайта не доставлена»:

```bash
cat /opt/portfolio-bot/data/undelivered_orders.jsonl
```

API включается `API_PORT` в `.env` (install.sh ставит 8081) и слушает только 127.0.0.1.
Наружу его отдаёт Caddy барбер-бота: `https://<IP-через-дефисы>.sslip.io:8443/portfolio/api/order`
(см. `deploy/Caddyfile` в репозитории barber-bot). Защита: CORS только для `SITE_ORIGINS`,
скрытое поле-ловушка, не больше 5 заявок в час с одного IP, тело до 8 КБ.

## Хостинг

Бот работает через long polling, поэтому ему не нужен домен или HTTPS. Подойдёт любой VPS, свой компьютер или платформа, которая умеет запускать Docker-контейнер или Python-процесс (например, Railway, Fly.io, Render background worker).

### Установка на VPS (Ubuntu/Debian)

```bash
ssh root@IP_СЕРВЕРА
git clone https://github.com/qyvrex/case_portfolio.git /opt/portfolio-bot
bash /opt/portfolio-bot/deploy/install.sh   # создаст .env
nano /opt/portfolio-bot/.env                # впиши BOT_TOKEN, ADMIN_ID и ключи Platega
bash /opt/portfolio-bot/deploy/install.sh   # соберёт и запустит контейнер
```

Бот работает в Docker с `--restart unless-stopped`, поэтому сам поднимается после перезагрузки сервера. Обновить после `git push`: снова `bash /opt/portfolio-bot/deploy/install.sh`. Логи: `docker logs -f portfolio-bot`.

> Пока бот запущен на сервере, не запускай его локально: Telegram пускает только один экземпляр (ошибка `TelegramConflictError`).
