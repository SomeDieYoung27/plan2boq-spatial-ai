import json
from pathlib import Path
from typing import List

from .recipes import RecipeSpec
from .rules import RuleSet

DEFAULTS_DIR = Path(__file__).resolve().parent.parent / "standards" / "in"


def load_json(name: str) -> dict:
    with open(DEFAULTS_DIR / name, encoding="utf-8") as fh:
        return json.load(fh)


def default_rule_configs() -> List[dict]:
    return load_json("is1200_default_rules.json")["rules"]


def default_ruleset() -> RuleSet:
    return RuleSet.from_configs(default_rule_configs())


def default_recipes() -> List[RecipeSpec]:
    return [RecipeSpec.model_validate(r) for r in load_json("default_recipes.json")["recipes"]]
