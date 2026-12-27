"""Base de tickets (SQLite) y sus reglas. No conoce MCP ni a los agentes.

Valida todo lo que recibe: no supone que quien llama ya lo hizo. Cada fallo es un
``TicketError`` con un código estable:

    INVALID_INPUT   un dato no cumple el formato; reintentar igual no sirve
    NOT_FOUND       no hay un ticket con ese id que pertenezca a ese empleado
    STORAGE_ERROR   falló la base; puede andar si se reintenta

Uso (carga tickets de ejemplo; no pisa los que ya existen):
    python -m mcp_server.store --seed evals/tickets_seed.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "tickets.db"
CATEGORIES = ("IT", "HR", "Finance")
STATUSES = ("OPEN", "IN_PROGRESS", "CLOSED")
TICKET_ID = re.compile(r"TICK-[A-Z0-9]{6}")
EMAIL = re.compile(r"[a-z0-9][a-z0-9._+-]{0,63}@nubbix\.com")
KEY = re.compile(r"[\w:.-]{1,200}", re.ASCII)
ID_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sin 0/O ni 1/I: el empleado lo copia a mano
MIN_DESCRIPTION, MAX_DESCRIPTION = 10, 1000

# Extiende el esquema de referencia con created_at e idempotency_key (ver README).
SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id       TEXT PRIMARY KEY,
    employee_email  TEXT NOT NULL,
    category        TEXT NOT NULL CHECK (category IN ('IT', 'HR', 'Finance')),
    description     TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('OPEN', 'IN_PROGRESS', 'CLOSED')),
    created_at      TEXT NOT NULL,
    idempotency_key TEXT,
    UNIQUE (employee_email, idempotency_key)
)
"""


class TicketError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    employee_email: str
    category: str
    description: str
    status: str
    created_at: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def _invalid(message: str) -> TicketError:
    return TicketError("INVALID_INPUT", message)


def _text(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise _invalid(f"{name} debe ser texto")
    return value.strip()


def valid_email(value: object) -> str:
    email = _text(value, "employee_email").lower()
    if not EMAIL.fullmatch(email):
        raise _invalid("employee_email debe ser una dirección @nubbix.com")
    return email


def valid_ticket_id(value: object) -> str:
    ticket_id = _text(value, "ticket_id").upper()
    if not TICKET_ID.fullmatch(ticket_id):
        raise _invalid("ticket_id debe tener el formato TICK-XXXXXX (6 letras o números)")
    return ticket_id


def valid_category(value: object) -> str:
    category = _text(value, "category")
    if category not in CATEGORIES:
        raise _invalid(f"category debe ser una de {', '.join(CATEGORIES)}")
    return category


def valid_description(value: object) -> str:
    raw = _text(value, "description")
    if any(ord(ch) < 32 and ch not in "\n\t\r" for ch in raw):
        raise _invalid("description tiene caracteres de control")
    text = " ".join(raw.split())
    if not MIN_DESCRIPTION <= len(text) <= MAX_DESCRIPTION:
        raise _invalid(f"description debe tener entre {MIN_DESCRIPTION} y {MAX_DESCRIPTION} caracteres")
    return text


def valid_key(value: object) -> str | None:
    if value is None:
        return None
    key = _text(value, "idempotency_key")
    if not KEY.fullmatch(key):
        raise _invalid("idempotency_key admite hasta 200 letras, números y : . _ -")
    return key


class TicketStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        with self._connect() as db:
            db.execute(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Una conexión por operación: confirma si salió bien, deshace si no."""
        db = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self._path, timeout=5)
            db.row_factory = sqlite3.Row
            with db:
                yield db
        except (sqlite3.Error, OSError) as exc:
            raise TicketError("STORAGE_ERROR", "la base de tickets no está disponible") from exc
        finally:
            if db is not None:
                db.close()

    def create(self, employee_email: object, category: object, description: object, idempotency_key: object = None) -> Ticket:
        """Crea un ticket OPEN. Con la misma clave de idempotencia devuelve el ya creado."""
        email, category = valid_email(employee_email), valid_category(category)
        description, key = valid_description(description), valid_key(idempotency_key)
        with self._connect() as db:
            for _ in range(5):
                ticket_id = "TICK-" + "".join(secrets.choice(ID_ALPHABET) for _ in range(6))
                now = datetime.now(UTC).isoformat(timespec="seconds")
                inserted = db.execute(
                    "INSERT OR IGNORE INTO tickets VALUES (?, ?, ?, ?, 'OPEN', ?, ?)",
                    (ticket_id, email, category, description, now, key),
                ).rowcount
                if inserted:
                    return Ticket(ticket_id, email, category, description, "OPEN", now)
                row = db.execute(
                    "SELECT * FROM tickets WHERE employee_email = ? AND idempotency_key = ?", (email, key)
                ).fetchone()
                if row is not None:
                    return _ticket(row)
                # El id sorteado ya existía: se prueba con otro.
        raise TicketError("STORAGE_ERROR", "no se pudo generar un id de ticket")

    def get(self, ticket_id: object, employee_email: object) -> Ticket:
        """Solo tickets propios. Uno ajeno responde igual que uno inexistente."""
        ticket_id, email = valid_ticket_id(ticket_id), valid_email(employee_email)
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM tickets WHERE ticket_id = ? AND employee_email = ?", (ticket_id, email)
            ).fetchone()
        if row is None:
            raise TicketError("NOT_FOUND", f"no hay un ticket {ticket_id} a nombre de este empleado")
        return _ticket(row)

    def seed(self, rows: list[dict]) -> int:
        """Carga tickets con id y estado dados. No modifica los existentes."""
        added = 0
        with self._connect() as db:
            for row in rows:
                if row["status"] not in STATUSES:
                    raise _invalid(f"status debe ser uno de {', '.join(STATUSES)}")
                values = (
                    valid_ticket_id(row["ticket_id"]), valid_email(row["employee_email"]), valid_category(row["category"]),
                    valid_description(row["description"]), row["status"], datetime.now(UTC).isoformat(timespec="seconds"),
                )  # fmt: skip
                added += db.execute("INSERT OR IGNORE INTO tickets VALUES (?, ?, ?, ?, ?, ?, NULL)", values).rowcount
        return added

    def all(self) -> list[Ticket]:
        """Para inspección y evals. No está expuesto como tool."""
        with self._connect() as db:
            return [_ticket(r) for r in db.execute("SELECT * FROM tickets ORDER BY created_at, ticket_id")]


def _ticket(row: sqlite3.Row) -> Ticket:
    return Ticket(**{name: row[name] for name in Ticket.__dataclass_fields__})


def db_path() -> Path:
    value = os.getenv("TICKETS_DB_PATH", "").strip()
    path = Path(value) if value else DEFAULT_DB
    return path if path.is_absolute() else DEFAULT_DB.parents[1] / path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Carga tickets de ejemplo en la base.")
    parser.add_argument("--seed", type=Path, required=True, help="JSONL con los tickets")
    args = parser.parse_args(argv)
    try:
        rows = [json.loads(line) for line in args.seed.read_text(encoding="utf-8").splitlines() if line.strip()]
        print(f"{TicketStore(db_path()).seed(rows)} tickets agregados en {db_path()}")
    except (OSError, ValueError, KeyError, TicketError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
