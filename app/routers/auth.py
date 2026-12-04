from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.db import get_conn
from app.security import create_token, verify_password

router = APIRouter()


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/api/v1/auth/login")
def login(payload: LoginRequest):
    conn = get_conn()
    try:
        user = conn.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (payload.username,),
        ).fetchone()
        if user is None or not verify_password(payload.password, user["password_hash"]):
            raise HTTPException(
                status_code=401,
                detail={
                    "error_code": "INVALID_CREDENTIALS",
                    "message": "Credenciales inválidas",
                },
            )
        accounts = conn.execute(
            "SELECT account_id, currency FROM accounts WHERE owner_id = ? ORDER BY account_id",
            (user["id"],),
        ).fetchall()
        return {
            "access_token": create_token(user["id"], user["username"]),
            "token_type": "bearer",
            "accounts": [dict(row) for row in accounts],
        }
    finally:
        conn.close()
