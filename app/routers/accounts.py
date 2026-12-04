from fastapi import APIRouter, Depends, HTTPException

from app.db import get_conn
from app.security import get_current_user

router = APIRouter()


@router.get("/api/v1/accounts/{account_id}")
def get_account(account_id: str, user: dict = Depends(get_current_user)):
    conn = get_conn()
    try:
        account = conn.execute(
            "SELECT account_id, owner_id, balance, currency FROM accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if account is None:
            raise HTTPException(
                status_code=404,
                detail={"error_code": "ACCOUNT_NOT_FOUND", "message": "Cuenta no existe"},
            )
        if account["owner_id"] != user["id"]:
            raise HTTPException(
                status_code=403,
                detail={"error_code": "ACCOUNT_FORBIDDEN", "message": "La cuenta no pertenece al usuario autenticado"},
            )
        recent = conn.execute(
            "SELECT id, from_account, to_account, amount, fee, currency, created_at "
            "FROM transfers WHERE from_account = ? OR to_account = ? "
            "ORDER BY id DESC LIMIT 10",
            (account_id, account_id),
        ).fetchall()
        return {
            "account_id": account["account_id"],
            "balance": account["balance"],
            "currency": account["currency"],
            "recent_transfers": [dict(row) for row in recent],
        }
    finally:
        conn.close()
