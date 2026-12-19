"""Заявки клиентов: с сайта, из брифа «Хочу такой же» и из «Написать мне». Хранятся в SQLite.

Статусы: new → work → done, из new и work можно в rejected, закрытую заявку можно вернуть в work.
"""
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

NEW, WORK, DONE, REJECTED = "new", "work", "done", "rejected"
OPEN_STATUSES = (NEW, WORK)
CLOSED_STATUSES = (DONE, REJECTED)
TRANSITIONS = {
    NEW: frozenset({WORK, REJECTED}),
    WORK: frozenset({DONE, REJECTED}),
    DONE: frozenset({WORK}),
    REJECTED: frozenset({WORK}),
}
SITE, BOT = "site", "bot"

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT NOT NULL,
    client_id    INTEGER,
    client_name  TEXT NOT NULL,
    contact      TEXT NOT NULL DEFAULT '',
    service      TEXT NOT NULL DEFAULT '',
    business     TEXT NOT NULL DEFAULT '',
    budget       TEXT NOT NULL DEFAULT '',
    deadline     TEXT NOT NULL DEFAULT '',
    message      TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'new',
    invoice_code TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_client ON orders(client_id);
"""


@dataclass(frozen=True)
class NewOrder:
    """Что известно о заявке в момент её создания."""
    source: str
    client_name: str
    client_id: int | None = None     # есть, если клиент пришёл из Telegram: ему можно ответить из бота
    contact: str = ""
    service: str = ""
    business: str = ""
    budget: str = ""
    deadline: str = ""
    message: str = ""


@dataclass(frozen=True)
class Order(NewOrder):
    id: int = 0
    status: str = NEW
    invoice_code: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES


def _order(row: sqlite3.Row) -> Order:
    data = dict(row)
    data["created_at"] = datetime.fromisoformat(data["created_at"])
    data["updated_at"] = datetime.fromisoformat(data["updated_at"])
    return Order(**data)


class OrderStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    def create(self, new: NewOrder, now: datetime) -> Order:
        stamp = now.isoformat()
        with self._db:
            cursor = self._db.execute(
                "INSERT INTO orders (source, client_id, client_name, contact, service, business,"
                " budget, deadline, message, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new.source, new.client_id, new.client_name, new.contact, new.service, new.business,
                 new.budget, new.deadline, new.message, stamp, stamp),
            )
        order = self.get(int(cursor.lastrowid or 0))
        assert order is not None, "заявка не сохранилась"
        return order

    def get(self, order_id: int) -> Order | None:
        row = self._db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return _order(row) if row else None

    def by_status(self, statuses: tuple[str, ...], limit: int = 20) -> list[Order]:
        marks = ", ".join("?" * len(statuses))
        rows = self._db.execute(
            f"SELECT * FROM orders WHERE status IN ({marks}) ORDER BY id DESC LIMIT ?",  # noqa: S608
            (*statuses, limit),
        ).fetchall()
        return [_order(r) for r in rows]

    def latest_open_for_client(self, client_id: int) -> Order | None:
        """Последняя незакрытая заявка клиента: к ней привязываем его новые сообщения."""
        row = self._db.execute(
            "SELECT * FROM orders WHERE client_id = ? AND status IN (?, ?) ORDER BY id DESC LIMIT 1",
            (client_id, *OPEN_STATUSES),
        ).fetchone()
        return _order(row) if row else None

    def set_status(self, order_id: int, status: str, now: datetime) -> Order:
        """Меняет статус. ValueError, если заявки нет или такой переход не разрешён."""
        order = self.get(order_id)
        if order is None:
            raise ValueError("Заявка не найдена.")
        if status not in TRANSITIONS[order.status]:
            raise ValueError("Статус уже изменён.")
        with self._db:
            self._db.execute("UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
                             (status, now.isoformat(), order_id))
        return self.get(order_id)  # type: ignore[return-value]

    def attach_invoice(self, order_id: int, code: str, now: datetime) -> Order | None:
        with self._db:
            self._db.execute("UPDATE orders SET invoice_code = ?, updated_at = ? WHERE id = ?",
                             (code, now.isoformat(), order_id))
        return self.get(order_id)
