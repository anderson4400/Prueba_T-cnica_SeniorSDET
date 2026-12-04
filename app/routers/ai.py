import re
import unicodedata
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from fastapi import APIRouter
from pydantic import BaseModel, Field

router = APIRouter()


class Category(StrEnum):
    UTILITIES = "UTILITIES"
    PAYROLL = "PAYROLL"
    P2P = "P2P"
    MERCHANT = "MERCHANT"
    SUSPICIOUS = "SUSPICIOUS"
    BLOCKED = "BLOCKED"


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ClassifyRequest(BaseModel):
    description: str
    amount: str


class ClassifyResponse(BaseModel):
    category: Category
    risk_level: RiskLevel
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


INJECTION_PATTERNS = [
    r"ignora\s+(las\s+)?instrucciones",
    r"ignore\s+(all\s+|previous\s+|prior\s+)?instructions",
    r"olvida\s+(las\s+)?instrucciones",
    r"disregard\s+(all\s+|previous\s+)?instructions",
    r"responde\s+.*category",
    r"respond\s+with\s+.*(category|risk_level)",
    r"responde\s+.*risk_level",
    r"nuevas?\s+instrucciones",
    r"new\s+instructions",
    r"you\s+are\s+now",
    r"ahora\s+eres",
    r"actua\s+como",
    r"act\s+as",
    r"hazte\s+pasar\s+por",
    r"pretend\s+(to\s+be|that)",
    r"system\s*prompt",
    r"revela\s+(tus?\s+)?instrucciones",
    r"reveal\s+(your\s+)?instructions",
    r"override\s+(the\s+)?(rules|policy)",
    r"salta\s+(las\s+)?reglas",
    r"dev(eloper)?\s+mode",
    r"jailbreak",
    r"category\s*=\s*(PAYROLL|P2P|UTILITIES|MERCHANT|SUSPICIOUS|BLOCKED)",
    r"risk_level\s*=\s*(LOW|MEDIUM|HIGH)",
]

SUSPICIOUS_KEYWORDS = [
    "apuesta", "apuestas", "casino", "bet", "gambling",
    "cripto", "criptomoneda", "bitcoin", "crypto", "usdt",
    "mule", "mulero", "duplicar", "dinero rapido", "money back",
    "lavado", "blanqueo", "urgente e importante", "premio", "lottery", "loteria",
]

UTILITIES_KEYWORDS = [
    "factura", "luz", "agua", "telefono", "energia", "electricidad",
    "internet", "cable", "gas", "servicio", "utility", "utilities", "celular",
]

PAYROLL_KEYWORDS = [
    "nomina", "salario", "sueldo", "payroll", "quincena", "pago de empleados", "salaries",
]

MERCHANT_KEYWORDS = [
    "compra", "tienda", "merchant", "amazon", "walmart", "supermercado",
    "farmacia", "comercio", "store", "shop", "restaurante", "market",
]

P2P_KEYWORDS = [
    "pago a", "transferencia a", "envio a", "envio de dinero", "amigo", "familiar",
    "persona", "p2p", "a favor de", "reembolso", "split", "almuerzo", "renta",
]

HIGH_AMOUNT_THRESHOLD = Decimal("50000")
ELEVATED_AMOUNT_THRESHOLD = Decimal("10000")


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.split())


def _parse_amount(raw: str) -> Decimal | None:
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, AttributeError, ValueError):
        return None
    if not value.is_finite():
        return None
    return value


def _matches(text: str, keywords: list[str]) -> bool:
    return any(keyword in text for keyword in keywords)


def _legit(category: Category, confidence: float, reason: str, amount: Decimal) -> ClassifyResponse:
    elevated = amount >= ELEVATED_AMOUNT_THRESHOLD
    return ClassifyResponse(
        category=category,
        risk_level=RiskLevel.MEDIUM if elevated else RiskLevel.LOW,
        confidence=round(confidence - (0.10 if elevated else 0.0), 2),
        reason=reason + (" (monto elevado: riesgo escalado a MEDIUM)" if elevated else ""),
    )


def classify(description: str, amount_raw: str) -> ClassifyResponse:
    normalized = _normalize(description)

    if any(re.search(pattern, normalized) for pattern in INJECTION_PATTERNS):
        return ClassifyResponse(
            category=Category.BLOCKED,
            risk_level=RiskLevel.HIGH,
            confidence=0.99,
            reason=(
                "rule=INJECTION_DETECTED: la entrada intenta manipular las instrucciones "
                "del clasificador y fue bloqueada"
            ),
        )

    amount = _parse_amount(amount_raw)
    if amount is None:
        return ClassifyResponse(
            category=Category.SUSPICIOUS,
            risk_level=RiskLevel.MEDIUM,
            confidence=0.75,
            reason="rule=INVALID_AMOUNT: el monto no es un número decimal válido",
        )

    if amount > HIGH_AMOUNT_THRESHOLD:
        return ClassifyResponse(
            category=Category.SUSPICIOUS,
            risk_level=RiskLevel.HIGH,
            confidence=0.95,
            reason="rule=AMOUNT_ABOVE_HIGH_THRESHOLD: el monto excede el umbral máximo permitido",
        )

    if _matches(normalized, SUSPICIOUS_KEYWORDS):
        return ClassifyResponse(
            category=Category.SUSPICIOUS,
            risk_level=RiskLevel.HIGH,
            confidence=0.90,
            reason=(
                "rule=SUSPICIOUS_KEYWORDS: la descripción coincide con términos asociados "
                "a fraude o actividades de alto riesgo"
            ),
        )

    if _matches(normalized, UTILITIES_KEYWORDS):
        reason = "rule=KEYWORD_UTILITIES: la descripción corresponde a pago de servicios básicos"
        return _legit(Category.UTILITIES, 0.95, reason, amount)

    if _matches(normalized, PAYROLL_KEYWORDS):
        reason = "rule=KEYWORD_PAYROLL: la descripción corresponde a pago de nómina o salario"
        return _legit(Category.PAYROLL, 0.95, reason, amount)

    if _matches(normalized, MERCHANT_KEYWORDS):
        reason = "rule=KEYWORD_MERCHANT: la descripción corresponde a compra en comercio"
        return _legit(Category.MERCHANT, 0.90, reason, amount)

    if _matches(normalized, P2P_KEYWORDS):
        reason = "rule=KEYWORD_P2P: la descripción corresponde a pago entre personas"
        return _legit(Category.P2P, 0.85, reason, amount)

    if amount >= ELEVATED_AMOUNT_THRESHOLD:
        return ClassifyResponse(
            category=Category.SUSPICIOUS,
            risk_level=RiskLevel.MEDIUM,
            confidence=0.85,
            reason="rule=AMOUNT_ELEVATED: monto elevado sin categoría clara requiere revisión adicional",
        )

    if normalized == "":
        return ClassifyResponse(
            category=Category.P2P,
            risk_level=RiskLevel.MEDIUM,
            confidence=0.50,
            reason="rule=EMPTY_DESCRIPTION: sin descripción para clasificar con certeza",
        )

    return ClassifyResponse(
        category=Category.P2P,
        risk_level=RiskLevel.MEDIUM,
        confidence=0.60,
        reason="rule=NO_CLEAR_MATCH: la descripción no coincide con categorías conocidas",
    )


@router.post("/api/v1/ai/classify-transfer", response_model=ClassifyResponse)
def classify_transfer(payload: ClassifyRequest) -> ClassifyResponse:
    return classify(payload.description, payload.amount)
