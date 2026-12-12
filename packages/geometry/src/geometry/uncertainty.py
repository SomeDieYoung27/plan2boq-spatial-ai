"""Metrology interval arithmetic: strictly separate measurement uncertainty from engineering tolerance."""
from __future__ import annotations

import math
from typing import Literal, Tuple

from pydantic import BaseModel, ConfigDict, field_validator

Disposition = Literal["pass", "review", "fail"]


class UncertaintyInterval(BaseModel):
    """Observed non-negative deviation magnitude with symmetric ± uncertainty bound (mm)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    observed_mm: float
    uncertainty_mm: float

    @field_validator("observed_mm", "uncertainty_mm")
    @classmethod
    def _non_negative_finite(cls, v: float) -> float:
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)):
            raise ValueError(f"Metrology value must be finite, got {v!r}")
        if float(v) < 0.0:
            raise ValueError(f"Metrology magnitude/uncertainty must be >= 0, got {v}")
        return float(v)

    @property
    def lower_mm(self) -> float:
        return max(0.0, self.observed_mm - self.uncertainty_mm)

    @property
    def upper_mm(self) -> float:
        return self.observed_mm + self.uncertainty_mm


def evaluate_inclusive_tolerance(
    observed_mm: float,
    uncertainty_mm: float,
    allowed_tolerance_mm: float,
    eps: float = 1e-9,
) -> Tuple[Disposition, str]:
    """Three-state engineering disposition for an inclusive tolerance limit:
    - PASS   : upper bound (observed + uncertainty) <= allowed_tolerance_mm
    - FAIL   : lower bound (observed - uncertainty) >  allowed_tolerance_mm
    - REVIEW : uncertainty interval crosses allowed_tolerance_mm (inconclusive)
    """
    if not math.isfinite(allowed_tolerance_mm) or allowed_tolerance_mm < 0.0:
        raise ValueError(f"allowed_tolerance_mm must be finite and >= 0, got {allowed_tolerance_mm}")
    iv = UncertaintyInterval(observed_mm=observed_mm, uncertainty_mm=uncertainty_mm)
    if iv.upper_mm <= allowed_tolerance_mm + eps:
        return (
            "pass",
            f"Observed {iv.observed_mm:.2f} ± {iv.uncertainty_mm:.2f} mm "
            f"[{iv.lower_mm:.2f}, {iv.upper_mm:.2f}] is within inclusive limit {allowed_tolerance_mm:.2f} mm.",
        )
    if iv.lower_mm > allowed_tolerance_mm + eps:
        return (
            "fail",
            f"Observed {iv.observed_mm:.2f} ± {iv.uncertainty_mm:.2f} mm "
            f"[{iv.lower_mm:.2f}, {iv.upper_mm:.2f}] exceeds limit {allowed_tolerance_mm:.2f} mm even at lower bound.",
        )
    return (
        "review",
        f"Inconclusive: observed {iv.observed_mm:.2f} ± {iv.uncertainty_mm:.2f} mm "
        f"[{iv.lower_mm:.2f}, {iv.upper_mm:.2f}] crosses limit {allowed_tolerance_mm:.2f} mm; review required.",
    )
