"""
Dimension-string parsing. Indian drawings mix millimetres ("3000"), metres ("3.00")
and feet-inches ("10'-6\"", "9\""). Everything comes out in metres.
"""
import re
from typing import Optional

FOOT = 0.3048
INCH = 0.0254

_QUOTES = str.maketrans({"′": "'", "’": "'", "″": '"', "”": '"', "“": '"'})

_FT_IN = re.compile(
    r"""^(?P<ft>\d+(?:\.\d+)?)\s*'\s*-?\s*
        (?:(?P<in>\d+(?:\.\d+)?)?(?:\s*(?P<num>\d+)\s*/\s*(?P<den>\d+))?\s*(?:"|'')?)?$""",
    re.VERBOSE,
)
_INCH_ONLY = re.compile(r"""^(?P<in>\d+(?:\.\d+)?)(?:\s+(?P<num>\d+)\s*/\s*(?P<den>\d+))?\s*(?:"|'')$""")
_WITH_UNIT = re.compile(r"^(?P<v>\d+(?:\.\d+)?)\s*(?P<u>mm|cm|m|mtr|mtrs)\.?$", re.IGNORECASE)
_BARE = re.compile(r"^\d+(?:\.\d+)?$")

_UNIT_FACTORS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "mtr": 1.0, "mtrs": 1.0}


def _fraction(num, den) -> float:
    return float(num) / float(den) if num and den and float(den) else 0.0


def parse_dimension(text: str, unit: str = "auto") -> Optional[float]:
    """Return metres, or None if `text` isn't a dimension."""
    if not text:
        return None
    s = text.strip().translate(_QUOTES).replace(",", "")
    if not s:
        return None

    m = _FT_IN.match(s)
    if m and "'" in s:
        inches = float(m.group("in") or 0) + _fraction(m.group("num"), m.group("den"))
        return round(float(m.group("ft")) * FOOT + inches * INCH, 6)

    m = _INCH_ONLY.match(s)
    if m:
        return round((float(m.group("in")) + _fraction(m.group("num"), m.group("den"))) * INCH, 6)

    m = _WITH_UNIT.match(s)
    if m:
        return round(float(m.group("v")) * _UNIT_FACTORS[m.group("u").lower()], 6)

    if _BARE.match(s):
        value = float(s)
        if unit == "mm":
            return value / 1000
        if unit == "m":
            return value
        if unit == "ft_in":
            return None  # a bare number on a feet-inch drawing is ambiguous
        # auto: integers are mm; decimals are metres unless implausibly large for metres
        if "." not in s:
            return value / 1000 if value >= 50 else None
        return value if value < 50 else value / 1000
    return None
