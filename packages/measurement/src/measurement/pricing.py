"""Shared canonical unit normalization and pricing service used by BOTH audit_engine and Excel BOM."""
from __future__ import annotations

from decimal import Decimal
from typing import Dict, Optional, Tuple

from core_bim.contracts import RateEntry

# Canonical SI conversion factors: raw unit alias -> (canonical_unit, factor_to_canonical)
UNIT_CONVERSIONS: Dict[str, Tuple[str, Decimal]] = {
    "m": ("m", Decimal("1")),
    "rm": ("m", Decimal("1")),
    "mm": ("m", Decimal("0.001")),
    "cm": ("m", Decimal("0.01")),
    "ft": ("m", Decimal("0.3048")),
    "rft": ("m", Decimal("0.3048")),
    "in": ("m", Decimal("0.0254")),
    "m2": ("m2", Decimal("1")),
    "sqm": ("m2", Decimal("1")),
    "sqft": ("m2", Decimal("0.09290304")),
    "sft": ("m2", Decimal("0.09290304")),
    "m3": ("m3", Decimal("1")),
    "cum": ("m3", Decimal("1")),
    "cft": ("m3", Decimal("0.0283168466")),
    "nos": ("nos", Decimal("1")),
    "no": ("nos", Decimal("1")),
    "ea": ("nos", Decimal("1")),
    "each": ("nos", Decimal("1")),
    "count": ("nos", Decimal("1")),
}


def normalize_quantity(qty: Decimal, raw_unit: str) -> Optional[Tuple[Decimal, str]]:
    """Convert `qty` in `raw_unit` to canonical SI unit; returns None if unsupported."""
    key = raw_unit.strip().lower()
    if key not in UNIT_CONVERSIONS:
        return None
    canonical_unit, factor = UNIT_CONVERSIONS[key]
    return ((qty * factor).quantize(Decimal("0.0001")), canonical_unit)


def convert_rate_to_canonical(rate: RateEntry, target_canonical_unit: str) -> Optional[Decimal]:
    """Convert a RateEntry's unit_rate into price per `target_canonical_unit` (e.g. $/ft -> $/m)."""
    rate_norm = normalize_quantity(Decimal("1"), rate.unit)
    if rate_norm is None or rate_norm[1] != target_canonical_unit:
        return None
    return rate.unit_rate / rate_norm[0]


def price_quantity(
    qty: Decimal,
    canonical_unit: str,
    rate: Optional[RateEntry],
) -> Optional[Tuple[Decimal, Decimal]]:
    """Return (unit_rate_per_canonical, extended_amount) rounded to 2 decimals, or None if unpriced/incompatible."""
    if rate is None:
        return None
    unit_rate = convert_rate_to_canonical(rate, canonical_unit)
    if unit_rate is None:
        return None
    extended = (qty * unit_rate).quantize(Decimal("0.01"))
    return (unit_rate.quantize(Decimal("0.0001")), extended)
