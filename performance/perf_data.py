"""Datos de prueba de carga e integridad financiera post-carga sobre el SQLite del SUT.

- Provisiona un pool de usuarios fijos (`perf_u0`, `perf_u1`, ...) con dos cuentas DOP
  cada uno (`PERF-U<n>-1/2`), para no tocar los datos seed ni depender de su saldo.
- Verifica la integridad al terminar la carga: sin saldos negativos, sin débitos
  duplicados por Idempotency-Key y conservación exacta del dinero (solo se pierde la comisión).

Todo el dinero se maneja como `Decimal`; todas las consultas son parametrizadas.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal

PERF_USER_PREFIX = "perf_u"
PERF_ACCOUNT_PREFIX = "PERF-U"
PERF_CURRENCY = "DOP"
PERF_INITIAL_BALANCE = Decimal("1000000.00")
ACCOUNTS_PER_USER = 2


@dataclass(frozen=True)
class PerfUser:
    username: str
    accounts: tuple[str, ...]


def perf_users(pool_size: int) -> list[PerfUser]:
    """Nombres deterministas: los workers de Locust los conocen sin acceder a la DB."""
    return [
        PerfUser(
            username=f"{PERF_USER_PREFIX}{i}",
            accounts=tuple(f"{PERF_ACCOUNT_PREFIX}{i}-{n}" for n in range(1, ACCOUNTS_PER_USER + 1)),
        )
        for i in range(pool_size)
    ]


def _connect(db_path: str) -> sqlite3.Connection:
    if not os.path.exists(db_path):
        raise FileNotFoundError(
            f"[perf] No existe el SQLite del SUT en '{db_path}'. Revisa DB_PATH: debe ser la MISMA base que usa el SUT."
        )
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _hash_password_for_sut(password: str) -> str:
    """Replica `hash_password` de app/security.py (PBKDF2-HMAC-SHA256, 200k iteraciones)."""
    salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"{salt.hex()}${derived.hex()}"


def _delete_perf_data(conn: sqlite3.Connection) -> None:
    accounts = [
        row["account_id"]
        for row in conn.execute(
            "SELECT account_id FROM accounts WHERE account_id LIKE ?", (f"{PERF_ACCOUNT_PREFIX}%",)
        )
    ]
    for account_id in accounts:
        conn.execute("DELETE FROM transfers WHERE from_account = ? OR to_account = ?", (account_id, account_id))
    user_ids = [
        row["id"]
        for row in conn.execute("SELECT id FROM users WHERE username LIKE ?", (f"{PERF_USER_PREFIX}%",))
    ]
    for user_id in user_ids:
        conn.execute("DELETE FROM idempotency_keys WHERE user_id = ?", (user_id,))
    for account_id in accounts:
        conn.execute("DELETE FROM accounts WHERE account_id = ?", (account_id,))
    for user_id in user_ids:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def provision(db_path: str, pool_size: int, password: str) -> list[PerfUser]:
    """Recrea desde cero el pool de usuarios de carga con saldos conocidos."""
    users = perf_users(pool_size)
    password_hash = _hash_password_for_sut(password)  # mismo hash para todos: solo datos de carga
    conn = _connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _delete_perf_data(conn)
        for user in users:
            cursor = conn.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)", (user.username, password_hash)
            )
            for account_id in user.accounts:
                conn.execute(
                    "INSERT INTO accounts (account_id, owner_id, balance, currency) VALUES (?, ?, ?, ?)",
                    (account_id, cursor.lastrowid, str(PERF_INITIAL_BALANCE), PERF_CURRENCY),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return users


@dataclass
class IntegrityResult:
    checks: dict[str, bool] = field(default_factory=dict)
    details: dict[str, object] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(self.checks.values())


def verify_integrity(db_path: str, pool_size: int) -> IntegrityResult:
    result = IntegrityResult()
    perf_accounts = [account for user in perf_users(pool_size) for account in user.accounts]
    conn = _connect(db_path)
    try:
        # 1) Ninguna cuenta (de todo el SUT) con saldo negativo.
        negative = [
            {"account_id": row["account_id"], "balance": row["balance"]}
            for row in conn.execute("SELECT account_id, balance FROM accounts")
            if Decimal(row["balance"]) < 0
        ]
        result.checks["no_negative_balances"] = not negative
        result.details["negative_balances"] = negative

        # 2) Ningún Idempotency-Key con más de un débito registrado.
        duplicated = [
            {"idempotency_key": row["idempotency_key"], "transfers": row["n"]}
            for row in conn.execute(
                "SELECT idempotency_key, COUNT(*) AS n FROM transfers GROUP BY idempotency_key HAVING COUNT(*) > 1"
            )
        ]
        result.checks["no_duplicate_debits"] = not duplicated
        result.details["duplicate_idempotency_keys"] = duplicated

        # 3) Conservación exacta del dinero del pool: saldo inicial total - comisiones cobradas.
        # `provision` borra toda cuenta PERF-U* antes de crear el pool, así que el prefijo = el pool.
        pool_pattern = f"{PERF_ACCOUNT_PREFIX}%"
        balances = conn.execute(
            "SELECT balance FROM accounts WHERE account_id LIKE ?", (pool_pattern,)
        ).fetchall()
        transfers = conn.execute(
            "SELECT fee FROM transfers WHERE from_account LIKE ?", (pool_pattern,)
        ).fetchall()
        initial_total = PERF_INITIAL_BALANCE * len(perf_accounts)
        final_total = sum((Decimal(row["balance"]) for row in balances), Decimal("0"))
        fees_total = sum((Decimal(row["fee"]) for row in transfers), Decimal("0"))
        result.checks["money_conserved"] = (
            len(balances) == len(perf_accounts) and final_total == initial_total - fees_total
        )
        result.details["money"] = {
            "accounts": len(balances),
            "initial_total": str(initial_total),
            "final_total": str(final_total),
            "fees_total": str(fees_total),
            "expected_final_total": str(initial_total - fees_total),
            "transfers": len(transfers),
        }
    finally:
        conn.close()
    return result
