from decimal import ROUND_HALF_UP, Decimal
from typing import Optional


def to_decimal(value: float, step: float) -> Decimal:
    """Round half-up to `step` (e.g. 0.01), after dropping binary float noise."""
    cleaned = Decimal(repr(round(float(value), 6)))
    return cleaned.quantize(Decimal(repr(step)), rounding=ROUND_HALF_UP)


def product(*factors: Optional[Decimal]) -> Decimal:
    result = Decimal(1)
    for f in factors:
        if f is not None:
            result *= f
    return result
