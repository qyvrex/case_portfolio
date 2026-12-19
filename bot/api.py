"""HTTP API для формы заказа на сайте qyvrex.github.io. Работает в том же процессе, что и бот.

GET  /api/health  — проверка, что API живо
POST /api/order   — заявка: {name, contact, service, message}; приходит владельцу (ADMIN_ID) в Telegram

Клиенту отвечаем сразу, а в Telegram пересылаем в фоне с повторами: запрос к Telegram с сервера
бывает долгим, и человек не должен ждать его на сайте. Если все попытки не удались, заявка
сохраняется в data/undelivered_orders.jsonl, чтобы не потеряться.

Слушает только 127.0.0.1. Наружу по HTTPS его отдаёт Caddy на сервере
(путь /portfolio/ на том же домене, что и API барбер-бота).
"""
import asyncio
import html
import ipaddress
import json
import logging
import time
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot
from aiohttp import web

from bot.config import Settings
from bot.content import Content

log = logging.getLogger(__name__)

MAX_BODY = 8 * 1024
ORDERS_PER_HOUR = 5        # с одного IP: защита от спама заявками
OTHER_SERVICE = "other"
LIMITS = {"name": (2, 60), "contact": (3, 100), "message": (10, 2000)}
RETRY_DELAYS = (3, 15, 60)  # паузы между попытками переслать заявку в Telegram, секунды
SHUTDOWN_WAIT = 5           # сколько ждать незавершённые пересылки при остановке бота
UNDELIVERED_FILE = "undelivered_orders.jsonl"

SETTINGS_KEY = web.AppKey("settings", Settings)
CONTENT_KEY = web.AppKey("content", Content)
BOT_KEY = web.AppKey("bot", Bot)
LIMITER_KEY = web.AppKey("limiter", object)
DELIVERIES_KEY = web.AppKey("deliveries", set)


class BadOrder(ValueError):
    """Заявка заполнена неправильно. Текст ошибки показывается на сайте."""


@dataclass(frozen=True)
class Order:
    name: str
    contact: str
    service: str      # название услуги для владельца
    message: str


class RateLimiter:
    """Скользящее окно в памяти: не больше limit событий за window секунд с одного ключа."""

    def __init__(self, limit: int, window: float, clock=time.monotonic) -> None:
        self.limit, self.window, self._clock = limit, window, clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = self._clock()
        hits = self._hits[key]
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        if len(self._hits) > 10_000:  # не даём словарю расти бесконечно
            self._hits = defaultdict(deque, {k: v for k, v in self._hits.items() if v})
        return True


def service_titles(content: Content) -> dict[str, str]:
    """id услуги из формы → название. Список тот же, что в разделе «Услуги» бота."""
    services = content.section("services")
    titles = {item.id: item.title for item in services.items} if services else {}
    return {**titles, OTHER_SERVICE: "Другое / пока не знаю"}


def parse_order(body: object, content: Content) -> Order:
    if not isinstance(body, dict):
        raise BadOrder("Не получилось прочитать заявку. Обновите страницу.")
    fields = {}
    for key, (low, high) in LIMITS.items():
        value = body.get(key)
        if not isinstance(value, str):
            raise BadOrder(_field_error(key, low, high))
        # в имени и контакте схлопываем пробелы и переносы, в тексте задачи переносы оставляем
        value = value.strip() if key == "message" else " ".join(value.split())
        if not low <= len(value) <= high:
            raise BadOrder(_field_error(key, low, high))
        fields[key] = value
    titles = service_titles(content)
    service = body.get("service")
    if service not in titles:
        raise BadOrder("Выберите услугу из списка.")
    return Order(service=titles[service], **fields)


def _field_error(key: str, low: int, high: int) -> str:
    return {
        "name": "Напишите, как к вам обращаться.",
        "contact": "Оставьте контакт: Telegram (@username), телефон или e-mail.",
        "message": f"Опишите задачу хотя бы парой фраз (от {low} до {high} символов).",
    }[key]


def admin_text(order: Order) -> str:
    return (
        "🌐 <b>Заказ с сайта</b>\n"
        f"👤 {html.escape(order.name)}\n"
        f"📞 {html.escape(order.contact)}\n"
        f"🧩 {html.escape(order.service)}\n\n"
        f"{html.escape(order.message)}"
    )


def client_ip(request: web.Request) -> str:
    """За Caddy настоящий адрес в X-Forwarded-For. Заголовку верим, только если запрос пришёл с localhost."""
    remote = request.remote or ""
    try:
        local = ipaddress.ip_address(remote).is_loopback
    except ValueError:
        local = False
    forwarded = request.headers.get("X-Forwarded-For", "")
    if local and forwarded:
        return forwarded.split(",")[0].strip()
    return remote


def ok(data: dict, status: int = 200) -> web.Response:
    return web.json_response({"ok": True, "data": data}, status=status)


def fail(message: str, status: int) -> web.Response:
    return web.json_response({"ok": False, "error": message}, status=status)


@web.middleware
async def cors(request: web.Request, handler) -> web.StreamResponse:
    """Заявки принимаем только с нашего сайта (браузер проверяет это по CORS)."""
    origin = request.headers.get("Origin", "").rstrip("/")
    allowed = origin in request.app[SETTINGS_KEY].origins
    if request.method == "OPTIONS":
        response: web.StreamResponse = web.Response(status=204 if allowed else 403)
    elif request.method == "POST" and not allowed:
        response = fail("Заявки принимаются только с сайта.", 403)
    else:
        try:
            response = await handler(request)
        except web.HTTPException as e:
            response = fail(e.reason or "Ошибка запроса", e.status)
    if allowed:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Max-Age"] = "3600"
        response.headers["Vary"] = "Origin"
    response.headers["Cache-Control"] = "no-store"
    return response


async def health(request: web.Request) -> web.Response:
    return ok({"status": "up"})


async def order(request: web.Request) -> web.Response:
    app = request.app
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return fail("Не получилось прочитать заявку. Обновите страницу.", 400)
    if isinstance(body, dict) and body.get("w"):  # скрытое поле: человек его не видит, спам-боты заполняют
        return fail("Не получилось отправить заявку.", 400)
    if not app[LIMITER_KEY].allow(client_ip(request)):
        return fail("Слишком много заявок с этого устройства. Напишите мне в Telegram.", 429)
    try:
        parsed = parse_order(body, app[CONTENT_KEY])
    except BadOrder as e:
        return fail(str(e), 400)

    admin_id = app[SETTINGS_KEY].admin_id
    if not admin_id:
        log.error("Заявка с сайта не доставлена: ADMIN_ID не задан")
        return fail("Форма временно не работает. Напишите мне в Telegram.", 503)
    task = asyncio.create_task(deliver(app, admin_id, parsed))
    deliveries = app[DELIVERIES_KEY]
    deliveries.add(task)
    task.add_done_callback(deliveries.discard)
    log.info("Заявка с сайта принята: %s", parsed.service)
    return ok({"status": "accepted"}, status=202)


async def deliver(app: web.Application, admin_id: int, order: Order) -> None:
    """Пересылает заявку владельцу. Не вышло за все попытки или бот останавливается: сохраняем в файл."""
    try:
        for attempt, delay in enumerate((0, *RETRY_DELAYS), start=1):
            await asyncio.sleep(delay)
            try:
                await app[BOT_KEY].send_message(admin_id, admin_text(order))
                return
            except Exception:  # noqa: BLE001 — в фоне любая ошибка значит «пока не доставлено»
                log.warning("Заявка с сайта: попытка %d переслать в Telegram не удалась", attempt, exc_info=True)
    except asyncio.CancelledError:
        save_undelivered(app[SETTINGS_KEY].data_dir, order)
        raise
    log.error("Заявка с сайта не доставлена в Telegram, сохранена в %s", UNDELIVERED_FILE)
    save_undelivered(app[SETTINGS_KEY].data_dir, order)


def save_undelivered(data_dir: Path, order: Order) -> None:
    record = {"saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **asdict(order)}
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        with (data_dir / UNDELIVERED_FILE).open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        log.exception("Не удалось сохранить недоставленную заявку: %s", record)


async def finish_deliveries(app: web.Application) -> None:
    """При остановке даём пересылкам немного времени, остальные отменяем (они сохранят заявку в файл)."""
    pending = set(app[DELIVERIES_KEY])
    if not pending:
        return
    _, still_running = await asyncio.wait(pending, timeout=SHUTDOWN_WAIT)
    for task in still_running:
        task.cancel()
    await asyncio.gather(*still_running, return_exceptions=True)


def build_app(settings: Settings, content: Content, bot: Bot) -> web.Application:
    app = web.Application(client_max_size=MAX_BODY, middlewares=[cors])
    app[SETTINGS_KEY], app[CONTENT_KEY], app[BOT_KEY] = settings, content, bot
    app[LIMITER_KEY] = RateLimiter(ORDERS_PER_HOUR, 3600)
    app[DELIVERIES_KEY] = set()
    app.on_cleanup.append(finish_deliveries)
    app.router.add_get("/api/health", health)
    app.router.add_post("/api/order", order)
    app.router.add_route("OPTIONS", "/api/{tail:.*}", health)  # ответ на preflight собирает middleware
    return app


async def start(app: web.Application, host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    log.info("API заказов с сайта: http://%s:%s/api", host, port)
    return runner
