"""
Recipes map an element (type + spec + props) to BOQ line items.

Match conditions are a small declarative dict, e.g.
    {"spec.material": "brick", "props.thickness": {"between": [0.18, 0.26]}}
Values are compared literally, or with one of the operators in OPERATORS.
Quantities (Q objects) compare by their `.value`.
"""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from core_bim.legacy.schema import Q
from core_bim.legacy.view import ElementView

from .measures import MEASURES

_MISSING = object()

OPERATORS = {
    "eq": lambda v, arg: v == arg,
    "ne": lambda v, arg: v != arg,
    "in": lambda v, arg: v in arg,
    "gt": lambda v, arg: v is not None and v > arg,
    "gte": lambda v, arg: v is not None and v >= arg,
    "lt": lambda v, arg: v is not None and v < arg,
    "lte": lambda v, arg: v is not None and v <= arg,
    "between": lambda v, arg: v is not None and arg[0] <= v <= arg[1],
}


def _check_operators(match: Dict[str, Any]) -> Dict[str, Any]:
    for path, cond in match.items():
        if isinstance(cond, dict):
            unknown = set(cond) - set(OPERATORS) - {"exists"}
            if unknown:
                raise ValueError(f"unknown operator(s) {sorted(unknown)} for '{path}'")
    return match


class RecipeLineSpec(BaseModel):
    work_item_key: str
    description: str
    unit: str
    section: str
    trade: str
    measure: str
    params: Dict[str, Any] = Field(default_factory=dict)
    rate_code: Optional[str] = None
    # Extra conditions for this line only, e.g. {"spec.attrs.floor": "vitrified"}: one "Room finishes"
    # recipe then covers every combination of finishes
    when: Dict[str, Any] = Field(default_factory=dict)
    # One BOQ line per value of this path ("props.mark": a count line per door mark)
    split_by: Optional[str] = None

    @field_validator("measure")
    @classmethod
    def _known_measure(cls, value):
        if value not in MEASURES:
            raise ValueError(f"unknown measure '{value}'. Known: {sorted(MEASURES)}")
        return value

    @field_validator("when")
    @classmethod
    def _known_when_operators(cls, when):
        return _check_operators(when)

    def applies_to(self, el: ElementView) -> bool:
        return conditions_match(el, self.when)

    def split_value(self, el: ElementView) -> Optional[str]:
        """The value this line is split by for `el` ("D1"), or None when the line isn't split."""
        if not self.split_by:
            return None
        value = _resolve(el, self.split_by)
        return None if value is _MISSING or value in (None, "") else str(value)


class RecipeSpec(BaseModel):
    name: str
    element_type: str
    match: Dict[str, Any] = Field(default_factory=dict)
    priority: int = 0
    lines: List[RecipeLineSpec]
    scope: Literal["system", "org"] = "system"

    @field_validator("match")
    @classmethod
    def _known_operators(cls, match):
        return _check_operators(match)

    def matches(self, el: ElementView) -> bool:
        if el.type != self.element_type:
            return False
        return conditions_match(el, self.match)


def conditions_match(el: ElementView, match: Dict[str, Any]) -> bool:
    return all(_check(_resolve(el, path), cond) for path, cond in match.items())


def _resolve(el: ElementView, path: str) -> Any:
    root, _, rest = path.partition(".")
    current: Any = {"spec": el.spec, "props": el.props, "type": el.type}.get(root, _MISSING)
    for part in rest.split(".") if rest else []:
        if current is _MISSING or current is None:
            return _MISSING
        if isinstance(current, dict):
            current = current.get(part, _MISSING)
        else:
            current = getattr(current, part, _MISSING)
    if isinstance(current, Q):
        return current.value
    return current


def _check(value: Any, cond: Any) -> bool:
    if isinstance(cond, dict):
        for op, arg in cond.items():
            if op == "exists":
                if (value is not _MISSING and value is not None) != bool(arg):
                    return False
            elif value is _MISSING or not OPERATORS[op](value, arg):
                return False
        return True
    return value is not _MISSING and value == cond


def select_recipe(recipes: List[RecipeSpec], el: ElementView) -> Optional[RecipeSpec]:
    """Highest priority wins; organisation recipes win ties over system recipes."""
    candidates = [r for r in recipes if r.matches(el)]
    if not candidates:
        return None
    return max(candidates, key=lambda r: (r.priority, r.scope == "org"))
