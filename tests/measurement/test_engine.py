"""
BOQ engine tests against hand-calculated quantities.

Every expected number below is worked out by hand in the comment next to it, using the
IS 1200 default rules (rows rounded half-up to 0.01).
"""
from decimal import Decimal

from unittest import TestCase as SimpleTestCase
from pydantic import ValidationError

from measurement.engine.defaults import default_recipes, default_rule_configs, default_ruleset
from measurement.engine.engine import build_boq
from measurement.engine.recipes import RecipeSpec
from measurement.engine.rules import RuleSet
from core_bim.legacy.schema import (
    EXTERIOR,
    INTERIOR,
    Element,
    ElementGraph,
    Level,
    OpeningProps,
    Q,
    Spec,
    WallFace,
    WallProps,
)
from core_bim.legacy.view import ElementGraphView
from synthetic_gen.fixtures import sample_plan

LEVEL = Level(uid="L1", name="GF")
ALL = ("detected", "needs_review", "accepted", "edited", "manual")

BRICK = "masonry.brick.full.cm16"
HALF_BRICK = "masonry.brick.half.cm14"
PLASTER_INT = "plaster.internal.12mm.cm16"
PLASTER_EXT = "plaster.external.18mm.cm14"


def wall(uid="w1", length=4.0, thickness=0.23, height=2.85, faces=(INTERIOR, INTERIOR),
         face_lengths=None, material="brick", status="accepted"):
    face_lengths = face_lengths or (length, length)
    return Element(
        uid=uid, type="wall", level=LEVEL.uid, name=uid.upper(),
        props=WallProps(
            length=Q(value=length), thickness=Q(value=thickness), height=Q(value=height),
            faces=[WallFace(side="a", adjoins=faces[0], length=Q(value=face_lengths[0])),
                   WallFace(side="b", adjoins=faces[1], length=Q(value=face_lengths[1]))],
        ),
        spec=Spec(material=material), status=status,
    )


def opening(uid, kind, width, height, sill=0.0, host="w1", status="accepted"):
    return Element(
        uid=uid, type=kind, level=LEVEL.uid, name=uid.upper(),
        props=OpeningProps(width=Q(value=width), height=Q(value=height), sill=Q(value=sill),
                           mark=uid.upper(), host_wall=host),
        status=status,
    )


def run(*elements, rules=None, recipes=None, statuses=ALL):
    graph = ElementGraph(project="t", levels=[LEVEL], elements=list(elements))
    return build_boq(ElementGraphView.from_graph(graph, statuses),
                     recipes if recipes is not None else default_recipes(),
                     rules or default_ruleset())


def rules_with(**overrides):
    configs = default_rule_configs()
    for cfg in configs:
        cfg.update(overrides.get(cfg["trade"], {}))
    return RuleSet.from_configs(configs)


class SingleWallHandCalcTests(SimpleTestCase):
    """The worked example from the design doc."""

    def setUp(self):
        # Internal 230 mm brick wall 4.00 x 2.85, door D1 1.00 x 2.10, window W1 1.20 x 1.20
        self.draft = run(wall(), opening("d1", "door", 1.0, 2.1), opening("w1x", "window", 1.2, 1.2, sill=0.9))

    def test_brickwork_volume(self):
        # 4.00x0.23x2.85 = 2.622 -> 2.62; less D1 1.00x0.23x2.10 = 0.483 -> 0.48 and its lintel
        # (1.00 + 2x0.15)x0.23x0.15 = 0.04485 -> 0.04; less W1 1.20x0.23x1.20 = 0.3312 -> 0.33 and its lintel
        # 1.50x0.23x0.15 = 0.05175 -> 0.05. Net = 2.62 - 0.90 = 1.72
        line = self.draft.line(BRICK)
        self.assertEqual(line.quantity, Decimal("1.72"))
        self.assertEqual(line.unit, "m3")
        self.assertEqual([r.quantity for r in line.rows],
                         [Decimal("2.62"), Decimal("-0.48"), Decimal("-0.04"), Decimal("-0.33"), Decimal("-0.05")])

    def test_internal_plaster_both_faces(self):
        # 2 x 4.00x2.85 = 22.80; D1 2.10 m2 and W1 1.44 m2 are both in the 0.5-3 m2 band,
        # so each is deducted from one face only. Net = 22.80 - 2.10 - 1.44 = 19.26
        line = self.draft.line(PLASTER_INT)
        self.assertEqual(line.quantity, Decimal("19.26"))
        self.assertEqual(sum(1 for r in line.rows if r.is_deduction), 2)

    def test_no_external_plaster_for_internal_wall(self):
        self.assertNotIn(PLASTER_EXT, [ln.work_item_key for ln in self.draft.lines])

    def test_deduction_rows_trace_to_the_opening(self):
        line = self.draft.line(BRICK)
        self.assertEqual([r.element_uid for r in line.rows], ["w1", "d1", "d1", "w1x", "w1x"])

    def test_numbering_and_sections(self):
        self.assertEqual([(ln.item_no, ln.section, ln.work_item_key) for ln in self.draft.lines], [
            ("1.1", "Concrete", "concrete.lintel.rcc"),
            ("2.1", "Masonry", BRICK),
            ("3.1", "Plastering", PLASTER_INT),
            ("4.1", "Doors & Windows", "doors.shutter.unspecified"),
            ("4.2", "Doors & Windows", "doors.frame"),
            ("4.3", "Doors & Windows", "doors.count.d1"),
            ("4.4", "Doors & Windows", "windows.unit.unspecified"),
            ("4.5", "Doors & Windows", "windows.frame"),
            ("4.6", "Doors & Windows", "windows.count.w1x"),
        ])

    def test_doors_and_windows(self):
        # Lintels: (1.00 + 0.30)x0.23x0.15 = 0.04 and (1.20 + 0.30)x0.23x0.15 = 0.05 -> 0.09 m3
        # D1: shutter 1.00x2.10 = 2.10 m2, frame 2x2.10 + 1.00 = 5.20 m, 1 no.
        # W1: 1.20x1.20 = 1.44 m2, frame 2x(1.20 + 1.20) = 4.80 m, 1 no.
        got = {ln.work_item_key: ln.quantity for ln in self.draft.lines}
        self.assertEqual(got["concrete.lintel.rcc"], Decimal("0.09"))
        self.assertEqual((got["doors.shutter.unspecified"], got["doors.frame"], got["doors.count.d1"]),
                         (Decimal("2.10"), Decimal("5.20"), Decimal("1")))
        self.assertEqual((got["windows.unit.unspecified"], got["windows.frame"], got["windows.count.w1x"]),
                         (Decimal("1.44"), Decimal("4.80"), Decimal("1")))


class OpeningBandTests(SimpleTestCase):

    def test_small_opening_not_deducted_from_brickwork(self):
        # 0.30 x 0.30 = 0.09 m2 <= 0.1 m2: no deduction. 4.00x0.23x2.85 = 2.62
        draft = run(wall(), opening("v1", "window", 0.3, 0.3, sill=2.1))
        self.assertEqual(draft.line(BRICK).quantity, Decimal("2.62"))

    def test_band_boundary_is_inclusive(self):
        # Exactly 0.50 m2 falls in the "up to 0.5" band: no plaster deduction. 2 x 11.40 = 22.80
        draft = run(wall(), opening("v1", "window", 1.0, 0.5, sill=1.5))
        self.assertEqual(draft.line(PLASTER_INT).quantity, Decimal("22.80"))

    def test_large_opening_both_faces_and_reveals_on_external_wall(self):
        # External wall: face a internal, face b external, 4.00 long, 2.85 high, 230 mm thick.
        # W 2.40 x 1.50 = 3.60 m2 > 3 m2: deduct both faces, add reveals (default: external item).
        # Internal: 11.40 - 3.60 = 7.80
        # External: 11.40 - 3.60 + (2x1.50 + 2.40 + 2.40 sill) x 0.23 = 7.80 + 1.79 = 9.59
        draft = run(wall(faces=(INTERIOR, EXTERIOR)), opening("w2", "window", 2.4, 1.5, sill=0.75))
        self.assertEqual(draft.line(PLASTER_INT).quantity, Decimal("7.80"))
        self.assertEqual(draft.line(PLASTER_EXT).quantity, Decimal("9.59"))

    def test_door_reveals_have_no_sill(self):
        # Door 1.50 x 2.10 = 3.15 m2 > 3: reveals = (2x2.10 + 1.50) x 0.23 = 5.70x0.23 = 1.311 -> 1.31
        # External: 11.40 - 3.15 + 1.31 = 9.56
        draft = run(wall(faces=(INTERIOR, EXTERIOR)), opening("d3", "door", 1.5, 2.1))
        self.assertEqual(draft.line(PLASTER_EXT).quantity, Decimal("9.56"))

    def test_one_face_deduction_can_be_moved_to_external_face(self):
        # Same wall, D 1.00 x 2.10 = 2.10 m2 (one face). With one_face_deduct_from = external:
        # internal stays 11.40, external = 11.40 - 2.10 = 9.30
        rules = rules_with(plaster={"one_face_deduct_from": "external"})
        draft = run(wall(faces=(INTERIOR, EXTERIOR)), opening("d1", "door", 1.0, 2.1), rules=rules)
        self.assertEqual(draft.line(PLASTER_INT).quantity, Decimal("11.40"))
        self.assertEqual(draft.line(PLASTER_EXT).quantity, Decimal("9.30"))

    def test_lintel_deduction_on_by_default(self):
        # D 1.00 x 2.10: less 0.48 (as before); lintel (1.00 + 2x0.15) x 0.23 x 0.15 = 0.04485 -> 0.04
        # 2.62 - 0.48 - 0.04 = 2.10
        draft = run(wall(), opening("d1", "door", 1.0, 2.1))
        self.assertEqual(draft.line(BRICK).quantity, Decimal("2.10"))

    def test_wall_lower_than_its_door(self):
        # an old block's walls measured up to the plinth (1.37 m): 4.00 x 0.40 x 1.37 = 2.192 -> 2.19;
        # the door 1.00 x 2.10 is deducted up to the wall's top: 1.00 x 0.40 x 1.37 = 0.548 -> 0.55; no lintel
        draft = run(wall(thickness=0.4, height=1.37), opening("d1", "door", 1.0, 2.1))
        self.assertEqual(draft.line(BRICK).quantity, Decimal("1.64"))

    def test_lintel_deduction_can_be_switched_off(self):
        # 2.62 - 0.48 = 2.14
        rules = rules_with(brickwork={"lintel_deduction": {"enabled": False}})
        draft = run(wall(), opening("d1", "door", 1.0, 2.1), rules=rules)
        self.assertEqual(draft.line(BRICK).quantity, Decimal("2.14"))

    def test_company_can_change_band_limits(self):
        # A company that deducts every plaster opening from both faces:
        # 22.80 - 2 x 2.10 = 18.60
        rules = rules_with(plaster={"opening_deduction": [{"max_area": None, "deduct_faces": 2}]})
        draft = run(wall(), opening("d1", "door", 1.0, 2.1), rules=rules)
        self.assertEqual(draft.line(PLASTER_INT).quantity, Decimal("18.60"))


class RecipeTests(SimpleTestCase):

    def test_half_brick_wall_measured_in_m2(self):
        # 115 mm: 4.00 x 2.85 = 11.40, less door 2.10, less lintel (1.00 + 0.30) x 0.15 = 0.195 -> 0.20
        # -> 9.10 m2
        draft = run(wall(thickness=0.115), opening("d1", "door", 1.0, 2.1))
        line = draft.line(HALF_BRICK)
        self.assertEqual((line.unit, line.quantity), ("m2", Decimal("9.10")))
        self.assertNotIn(BRICK, [ln.work_item_key for ln in draft.lines])

    def test_unmatched_wall_is_reported_not_dropped_silently(self):
        draft = run(wall(material="stone"))
        self.assertEqual(draft.lines, [])
        self.assertTrue(any("no recipe" in i.message for i in draft.issues))

    def test_unhosted_opening_is_reported(self):
        draft = run(wall(), opening("d9", "door", 1.0, 2.1, host=None))
        self.assertEqual(draft.line(BRICK).quantity, Decimal("2.62"))
        self.assertTrue(any("not hosted" in i.message for i in draft.issues))
        self.assertTrue(any("lintel is not measured" in i.message for i in draft.issues))

    def test_org_recipe_wins_tie_over_system(self):
        org = RecipeSpec(name="Our brick wall", element_type="wall", scope="org",
                         match={"spec.material": "brick"},
                         lines=[{"work_item_key": "our.brick", "description": "Our brickwork", "unit": "m3",
                                 "section": "Masonry", "trade": "brickwork", "measure": "wall.volume"}])
        draft = run(wall(), recipes=default_recipes() + [org])
        self.assertEqual([ln.work_item_key for ln in draft.lines], ["our.brick"])

    def test_match_operators(self):
        spec = RecipeSpec(name="x", element_type="wall",
                          match={"props.thickness": {"gte": 0.2, "lt": 0.3}, "spec.attrs.mortar": {"exists": False},
                                 "spec.material": {"in": ["brick", "fly_ash_brick"]}},
                          lines=[])
        view = ElementGraphView.from_graph(ElementGraph(project="t", levels=[LEVEL], elements=[wall()]), ALL)
        self.assertTrue(spec.matches(view.elements[0]))

    def test_unknown_measure_or_operator_rejected(self):
        with self.assertRaises(ValidationError):
            RecipeSpec(name="x", element_type="wall", lines=[{"work_item_key": "k", "description": "d", "unit": "m2",
                                                              "section": "s", "trade": "t", "measure": "wall.magic"}])
        with self.assertRaises(ValidationError):
            RecipeSpec(name="x", element_type="wall", match={"props.thickness": {"approx": 0.2}}, lines=[])


class RuleValidationTests(SimpleTestCase):

    def test_bands_must_be_ascending_and_end_open(self):
        base = default_rule_configs()[1]
        for bands in ([{"max_area": 3.0, "deduct_faces": 1}, {"max_area": 0.5, "deduct_faces": 0},
                       {"max_area": None, "deduct_faces": 2}],
                      [{"max_area": 0.5, "deduct_faces": 0}]):
            with self.assertRaises(ValidationError):
                RuleSet.from_configs([{**base, "opening_deduction": bands}])


class ReviewStatusTests(SimpleTestCase):

    def test_rejected_elements_are_excluded(self):
        draft = run(wall(), opening("d1", "door", 1.0, 2.1, status="rejected"))
        self.assertEqual(draft.line(BRICK).quantity, Decimal("2.62"))

    def test_unreviewed_sources_are_flagged(self):
        draft = run(wall(status="needs_review"))
        self.assertTrue(draft.line(BRICK).has_unreviewed_sources)
        draft = run(wall(status="accepted"))
        self.assertFalse(draft.line(BRICK).has_unreviewed_sources)


class SamplePlanHandCalcTests(SimpleTestCase):
    """The whole sample plan (see takeoff/testing/sample_plan.py for the working)."""

    def test_quantities(self):
        graph = sample_plan.expected_graph()
        draft = build_boq(ElementGraphView.from_graph(graph, ALL), default_recipes(), default_ruleset())
        got = {ln.work_item_key: str(ln.quantity) for ln in draft.lines}
        self.assertEqual(got, sample_plan.EXPECTED_QUANTITIES)
