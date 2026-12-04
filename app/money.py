from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

from app.config import FEE_RATE

TWO_PLACES = Decimal("0.01")


def parse_amount(raw: str) -> Decimal:
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, AttributeError, ValueError) as exc:
        raise ValueError("amount must be a decimal string") from exc
    if not value.is_finite():
        raise ValueError("amount must be a finite number")
    if value != value.quantize(TWO_PLACES):
        raise ValueError("amount must have at most 2 decimal places")
    return value


def calculate_fee(amount: Decimal) -> Decimal:
    return (amount * FEE_RATE).quantize(TWO_PLACES, rounding=ROUND_HALF_EVEN)


def to_money_str(value: Decimal) -> str:
    return str(value.quantize(TWO_PLACES, rounding=ROUND_HALF_EVEN))
