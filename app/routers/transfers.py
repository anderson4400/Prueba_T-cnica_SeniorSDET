import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import config
from app.db import get_conn
from app.money import calculate_fee, parse_amount, to_money_str
from app.security import get_current_user

router = APIRouter()


class TransferRequest(BaseModel):
    from_account: str
    to_account: str
    amount: str
    currency: str


def _error(status_code: int, error_code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error_code": error_code, "message": message},
    )


def _request_hash(payload: TransferRequest) -> str:
    canonical = json.dumps(
        {
            "from_account": payload.from_account,
            "to_account": payload.to_account,
            "amount": payload.amount,
            "currency": payload.currency,
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@router.post("/api/v1/transfers", status_code=201)
def create_transfer(
    payload: TransferRequest,
    user: dict = Depends(get_current_user),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
):
    try:
        UUID(idempotency_key)
    except ValueError:
        raise _error(400, "INVALID_IDEMPOTENCY_KEY", "Idempotency-Key debe ser un UUID válido") from None

    try:
        amount = parse_amount(payload.amount)
    except ValueError as exc:
        raise _error(422, "INVALID_AMOUNT", str(exc)) from exc

    if amount < config.MIN_TRANSFER:
        raise _error(400, "AMOUNT_BELOW_MINIMUM", f"Monto mínimo es {config.MIN_TRANSFER}")
    if amount > config.MAX_TRANSFER:
        raise _error(400, "AMOUNT_EXCEEDS_MAXIMUM", f"Monto máximo por transacción es {config.MAX_TRANSFER}")
    if payload.from_account == payload.to_account:
        raise _error(400, "SAME_ACCOUNT", "No se permite transferir a la misma cuenta")

    fee = calculate_fee(amount)
    total_debited = amount + fee
    req_hash = _request_hash(payload)
    now = datetime.now(UTC).isoformat()

    conn = get_conn()
    committed = False
    try:
        conn.execute("BEGIN IMMEDIATE")

        stored = conn.execute(
            "SELECT request_hash, response_code, response_body FROM idempotency_keys "
            "WHERE key = ? AND user_id = ?",
            (idempotency_key, user["id"]),
        ).fetchone()
        if stored is not None:
            conn.rollback()
            if stored["request_hash"] != req_hash:
                raise _error(
                    409,
                    "IDEMPOTENCY_KEY_CONFLICT",
                    "El Idempotency-Key ya fue usado con un payload distinto",
                )
            return JSONResponse(
                status_code=stored["response_code"],
                content=json.loads(stored["response_body"]),
            )

        from_acc = conn.execute(
            "SELECT account_id, owner_id, balance, currency FROM accounts WHERE account_id = ?",
            (payload.from_account,),
        ).fetchone()
        if from_acc is None:
            raise _error(404, "ACCOUNT_NOT_FOUND", "Cuenta origen no existe")
        if from_acc["owner_id"] != user["id"]:
            raise _error(403, "ACCOUNT_FORBIDDEN", "La cuenta origen no pertenece al usuario autenticado")

        to_acc = conn.execute(
            "SELECT account_id, balance, currency FROM accounts WHERE account_id = ?",
            (payload.to_account,),
        ).fetchone()
        if to_acc is None:
            raise _error(404, "ACCOUNT_NOT_FOUND", "Cuenta destino no existe")

        if from_acc["currency"] != to_acc["currency"] or payload.currency != from_acc["currency"]:
            raise _error(400, "CURRENCY_MISMATCH", "No se permite transferir entre monedas distintas")

        from_balance = Decimal(from_acc["balance"])
        to_balance = Decimal(to_acc["balance"])
        if from_balance < total_debited:
            raise _error(400, "INSUFFICIENT_FUNDS", "Saldo insuficiente incluyendo la comisión")

        new_from = to_money_str(from_balance - total_debited)
        new_to = to_money_str(to_balance + amount)

        conn.execute(
            "UPDATE accounts SET balance = ? WHERE account_id = ?",
            (new_from, payload.from_account),
        )
        conn.execute(
            "UPDATE accounts SET balance = ? WHERE account_id = ?",
            (new_to, payload.to_account),
        )
        cursor = conn.execute(
            "INSERT INTO transfers (from_account, to_account, amount, fee, currency, idempotency_key, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                payload.from_account,
                payload.to_account,
                to_money_str(amount),
                to_money_str(fee),
                payload.currency,
                idempotency_key,
                now,
            ),
        )
        transfer_id = cursor.lastrowid

        response_body = {
            "transfer_id": transfer_id,
            "idempotency_key": idempotency_key,
            "from_account": payload.from_account,
            "to_account": payload.to_account,
            "amount": to_money_str(amount),
            "fee": to_money_str(fee),
            "total_debited": to_money_str(total_debited),
            "currency": payload.currency,
            "from_balance": new_from,
            "to_balance": new_to,
            "created_at": now,
        }
        conn.execute(
            "INSERT INTO idempotency_keys (key, user_id, request_hash, response_code, response_body, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (idempotency_key, user["id"], req_hash, 201, json.dumps(response_body), now),
        )
        conn.commit()
        committed = True
        return JSONResponse(status_code=201, content=response_body)
    except sqlite3.IntegrityError as exc:
        if not committed:
            conn.rollback()
        raise _error(400, "INSUFFICIENT_FUNDS", "Saldo insuficiente incluyendo la comisión") from exc
    except HTTPException:
        if not committed:
            conn.rollback()
        raise
    except Exception:
        if not committed:
            conn.rollback()
        raise
    finally:
        conn.close()
