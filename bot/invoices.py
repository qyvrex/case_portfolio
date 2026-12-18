"""Счета на оплату и платежи по ним. Хранятся в SQLite, чтобы пережить перезапуск бота.

Счёт (invoice) создаёт владелец командой /invoice. Платёж (payment) создаётся в Platega,
когда клиент нажимает «Оплатить»: ссылка Platega живёт 15 минут, поэтому у одного счёта
может быть несколько платежей, а оплаченным счёт становится по первому CONFIRMED.
"""
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

OPEN, PAID = "open", "paid"
PENDING, CONFIRMED, CANCELED, EXPIRED = "PENDING", "CONFIRMED", "CANCELED", "EXPIRED"
FINAL_STATUSES = frozenset({CONFIRMED, CANCELED, EXPIRED})
CODE_BYTES = 6

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    code        TEXT PRIMARY KEY,
    amount      TEXT NOT NULL,
    currency    TEXT NOT NULL,
    description TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    created_at  TEXT NOT NULL,
    paid_at     TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    tx_id      TEXT PRIMARY KEY,
    code       TEXT NOT NULL REFERENCES invoices(code),
    payer_id   INTEGER NOT NULL,
    url        TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'PENDING',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_status ON payments(status);
"""


@dataclass(frozen=True)
class Invoice:
    code: str
    amount: Decimal
    currency: str
    description: str
    status: str
    created_at: datetime
    paid_at: datetime | None

    @property
    def is_paid(self) -> bool:
        return self.status == PAID


@dataclass(frozen=True)
class Payment:
    tx_id: str
    code: str
    payer_id: int
    url: str
    status: str
    created_at: datetime


def _invoice(row: sqlite3.Row) -> Invoice:
    return Invoice(
        code=row["code"], amount=Decimal(row["amount"]), currency=row["currency"],
        description=row["description"], status=row["status"],
        created_at=datetime.fromisoformat(row["created_at"]),
        paid_at=datetime.fromisoformat(row["paid_at"]) if row["paid_at"] else None,
    )


def _payment(row: sqlite3.Row) -> Payment:
    return Payment(
        tx_id=row["tx_id"], code=row["code"], payer_id=row["payer_id"], url=row["url"],
        status=row["status"], created_at=datetime.fromisoformat(row["created_at"]),
    )


class InvoiceStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    def create(self, amount: Decimal, currency: str, description: str, now: datetime) -> Invoice:
        code = secrets.token_urlsafe(CODE_BYTES)
        with self._db:
            self._db.execute(
                "INSERT INTO invoices (code, amount, currency, description, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (code, str(amount), currency, description, now.isoformat()),
            )
        return Invoice(code, amount, currency, description, OPEN, now, None)

    def get(self, code: str) -> Invoice | None:
        row = self._db.execute("SELECT * FROM invoices WHERE code = ?", (code,)).fetchone()
        return _invoice(row) if row else None

    def recent(self, limit: int = 10) -> list[Invoice]:
        rows = self._db.execute(
            "SELECT * FROM invoices ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [_invoice(r) for r in rows]

    def add_payment(self, tx_id: str, code: str, payer_id: int, url: str, now: datetime) -> Payment:
        with self._db:
            self._db.execute(
                "INSERT INTO payments (tx_id, code, payer_id, url, created_at) VALUES (?, ?, ?, ?, ?)",
                (tx_id, code, payer_id, url, now.isoformat()),
            )
        return Payment(tx_id, code, payer_id, url, PENDING, now)

    def open_payment(self, code: str, payer_id: int, since: datetime) -> Payment | None:
        """Свежий неоплаченный платёж клиента по счёту: его ссылку можно отдать ещё раз."""
        row = self._db.execute(
            "SELECT * FROM payments WHERE code = ? AND payer_id = ? AND status = ?"
            " AND created_at >= ? ORDER BY created_at DESC LIMIT 1",
            (code, payer_id, PENDING, since.isoformat()),
        ).fetchone()
        return _payment(row) if row else None

    def latest_payment(self, code: str, payer_id: int) -> Payment | None:
        row = self._db.execute(
            "SELECT * FROM payments WHERE code = ? AND payer_id = ? ORDER BY created_at DESC LIMIT 1",
            (code, payer_id),
        ).fetchone()
        return _payment(row) if row else None

    def pending_payments(self) -> list[Payment]:
        rows = self._db.execute(
            "SELECT * FROM payments WHERE status = ? ORDER BY created_at", (PENDING,)
        ).fetchall()
        return [_payment(r) for r in rows]

    def finish_payment(self, tx_id: str, status: str, now: datetime) -> bool:
        """Закрывает платёж. True только при первом переходе из PENDING:
        Platega может прислать CONFIRMED повторно, а уведомлять нужно один раз."""
        if status not in FINAL_STATUSES:
            raise ValueError(f"не финальный статус: {status}")
        with self._db:
            changed = self._db.execute(
                "UPDATE payments SET status = ? WHERE tx_id = ? AND status = ?",
                (status, tx_id, PENDING),
            ).rowcount
            if changed and status == CONFIRMED:
                self._db.execute(
                    "UPDATE invoices SET status = ?, paid_at = ?"
                    " WHERE code = (SELECT code FROM payments WHERE tx_id = ?) AND status = ?",
                    (PAID, now.isoformat(), tx_id, OPEN),
                )
        return bool(changed)
