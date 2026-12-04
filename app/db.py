import sqlite3
from pathlib import Path

from app import config
from app.security import hash_password

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    balance TEXT NOT NULL CHECK (CAST(balance AS REAL) >= 0),
    currency TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_account TEXT NOT NULL REFERENCES accounts(account_id),
    to_account TEXT NOT NULL REFERENCES accounts(account_id),
    amount TEXT NOT NULL,
    fee TEXT NOT NULL,
    currency TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    key TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    request_hash TEXT NOT NULL,
    response_code INTEGER NOT NULL,
    response_body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (key, user_id)
);
"""


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = get_conn()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _seed(conn)
        conn.commit()
    finally:
        conn.close()


def _seed(conn: sqlite3.Connection) -> None:
    cursor = conn.execute("SELECT id FROM users WHERE username = ?", (config.SEED_USERNAME,))
    row = cursor.fetchone()
    if row is None:
        cursor = conn.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?)",
            (config.SEED_USERNAME, hash_password(config.SEED_PASSWORD)),
        )
        owner_id = cursor.lastrowid
    else:
        owner_id = row["id"]
    for account_id, currency, balance in config.SEED_ACCOUNTS:
        conn.execute(
            "INSERT OR IGNORE INTO accounts (account_id, owner_id, balance, currency) "
            "VALUES (?, ?, ?, ?)",
            (account_id, owner_id, balance, currency),
        )
