import os
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

JWT_SECRET = os.environ.get("JWT_SECRET", "dev-secret-change-me")
JWT_ALGORITHM = "HS256"
JWT_EXPIRES_MINUTES = int(os.environ.get("JWT_EXPIRES_MINUTES", "60"))

DB_PATH = os.environ.get("DB_PATH", str(BASE_DIR / "data" / "sut.db"))

SEED_USERNAME = os.environ.get("SEED_USERNAME", "demo_user")
SEED_PASSWORD = os.environ.get("SEED_PASSWORD", "Demo1234!")
SEED_ACCOUNTS = [
    ("DO-1001", "DOP", "75000.00"),
    ("DO-2002", "DOP", "25000.00"),
    ("US-3003", "USD", "10000.00"),
]

MIN_TRANSFER = Decimal("1.00")
MAX_TRANSFER = Decimal("50000.00")
FEE_RATE = Decimal("0.0015")
