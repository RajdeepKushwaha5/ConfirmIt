"""Transparent RTO risk rules. Every point comes with a written reason that is stored on the Kipps Contact."""

import re
from dataclasses import dataclass
from enum import StrEnum

POINTS_FIRST_ORDER = 15
POINTS_HIGH_VALUE = 20
POINTS_PINCODE_HIGH = 25
POINTS_PINCODE_MEDIUM = 10
POINTS_INCOMPLETE_ADDRESS = 20
POINTS_REPEAT_COD = 20
POINTS_NAME_MISMATCH = 15

HIGH_VALUE_MULTIPLE = 2.0
PINCODE_HIGH_RATE = 0.30
PINCODE_MEDIUM_RATE = 0.15
MIN_ADDRESS_CHARS = 15
REPEAT_COD_THRESHOLD = 2
MEDIUM_FROM = 30
HIGH_FROM = 60

_PINCODE = re.compile(r"\b\d{6}\b")
_DIGIT = re.compile(r"\d")


class Band(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True)
class RiskInput:
    order_amount: float
    store_median: float
    address: str
    is_first_order: bool = False
    pincode_rto_rate: float | None = None
    cod_orders_last_24h: int = 0
    name_mismatch: bool = False


@dataclass(frozen=True)
class RiskResult:
    score: int
    band: Band
    reasons: tuple[str, ...]


def address_is_incomplete(address: str) -> bool:
    """No house/flat number (a digit outside the pincode) or too short to find."""
    without_pin = _PINCODE.sub("", address or "").strip()
    return len(without_pin) < MIN_ADDRESS_CHARS or not _DIGIT.search(without_pin)


def band_for(score: int) -> Band:
    if score >= HIGH_FROM:
        return Band.HIGH
    if score >= MEDIUM_FROM:
        return Band.MEDIUM
    return Band.LOW


def _signals(order: RiskInput) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    if order.is_first_order:
        found.append((POINTS_FIRST_ORDER, "first order from this phone"))
    if order.store_median > 0 and order.order_amount > HIGH_VALUE_MULTIPLE * order.store_median:
        found.append((POINTS_HIGH_VALUE, "order value above 2x the store median"))
    rate = order.pincode_rto_rate
    if rate is not None and rate >= PINCODE_HIGH_RATE:
        found.append((POINTS_PINCODE_HIGH, f"pincode return rate {rate:.0%}"))
    elif rate is not None and rate >= PINCODE_MEDIUM_RATE:
        found.append((POINTS_PINCODE_MEDIUM, f"pincode return rate {rate:.0%}"))
    if address_is_incomplete(order.address):
        found.append((POINTS_INCOMPLETE_ADDRESS, "address has no house number or is too short"))
    if order.cod_orders_last_24h >= REPEAT_COD_THRESHOLD:
        found.append((POINTS_REPEAT_COD, f"{order.cod_orders_last_24h} other COD orders in 24 hours"))
    if order.name_mismatch:
        found.append((POINTS_NAME_MISMATCH, "name differs from past orders on this phone"))
    return found


def score(order: RiskInput) -> RiskResult:
    signals = _signals(order)
    total = sum(points for points, _ in signals)
    return RiskResult(score=total, band=band_for(total), reasons=tuple(reason for _, reason in signals))
