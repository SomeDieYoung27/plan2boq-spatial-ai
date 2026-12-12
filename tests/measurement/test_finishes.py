"""
Room finishes, doors and windows against hand-calculated quantities (IS 1200 default rules,
rows rounded half-up to 0.01). Room finishes come from the room types in project settings.
"""
from decimal import Decimal

from unittest import TestCase as SimpleTestCase
from pydantic import ValidationError

from measurement.engine.defaults import default_recipes, default_rule_configs
from measurement.engine.recipes import RecipeSpec
from measurement.engine.rules import PaintingRule, RuleSet
from tests.measurement.test_engine import LEVEL, opening, run, rules_with, wall
from core_bim.legacy.schema import (
    EXTERIOR,
    INTERIOR,
    Element,
    FaceRoom,
    Q,
    RoomCut,
    RoomGap,
    RoomProps,
    Spec,
)
from core_bim.legacy.project_settings import ProjectSettings

SETTINGS = ProjectSettings()


def room(uid, room_type, length=None, breadth=None, area=None, perimeter=None, cuts=(), status="accepted",
         **attr_changes):
    area = area if area is not None else length * breadth
    perimeter = perimeter if perimeter is not None else 2 * (length + breadth)
    attrs = {**SETTINGS.room_type(room_type).attrs(), **attr_changes}
    return Element(
        uid=uid, type="room", level=LEVEL.uid, name=uid.upper(),
        props=RoomProps(name=uid.upper(), area=Q(value=area), perimeter=Q(value=perimeter),
                        length=Q(value=length) if length else None, breadth=Q(value=breadth) if breadth else None,
                        cuts=[RoomCut(element=f"c{i}", area=a) for i, a in enumerate(cuts)]),
        spec=Spec(attrs=attrs), status=status,
    )


def faced_wall(uid, rooms_a=(), rooms_b=(), **kw):
    """A wall whose face a / b look onto rooms: rooms_x = [(room uid, length, [opening uids])]."""
    w = wall(uid=uid, **kw)
    for face, parts in zip(w.props.faces, (rooms_a, rooms_b)):
        face.rooms = [FaceRoom(room=r, length=ln, openings=list(ops)) for r, ln, ops in parts]
    return w


def quantities(draft):
    return {ln.work_item_key: ln.quantity for ln in draft.lines}


class BedroomTests(SimpleTestCase):
    """The example from the plan: a bedroom 3.00 x 4.00 clear with a 0.90 m door in a 230 mm wall."""

    def setUp(self):
        self.draft = run(
            room("bed", "bedroom", 3.0, 4.0),
            faced_wall("w1", rooms_a=[("bed", 4.0, ["d1"])], length=4.0),
            opening("d1", "door", 0.9, 2.1),
        )
        self.q = quantities(self.draft)

    def test_flooring_adds_half_the_doorway(self):
        # 3.00 x 4.00 = 12.00, add 0.5 x 0.90 x 0.23 = 0.1035 -> 0.10. Total 12.10
        self.assertEqual(self.q["flooring.vitrified"], Decimal("12.10"))
        rows = self.draft.line("flooring.vitrified").rows
        self.assertEqual([(r.element_uid, r.quantity) for r in rows], [("bed", Decimal("12.00")), ("d1", Decimal("0.10"))])

    def test_skirting_less_door_width(self):
        # perimeter 2 x (3.00 + 4.00) = 14.00, less D1 0.90 -> 13.10
        self.assertEqual(self.q["skirting.vitrified"], Decimal("13.10"))

    def test_ceiling_plaster_and_paint(self):
        self.assertEqual(self.q["plaster.ceiling.6mm.cm13"], Decimal("12.00"))
        self.assertEqual(self.q["paint.ceiling.emulsion"], Decimal("12.00"))
        self.assertNotIn("false_ceiling.gypsum", self.q)

    def test_interior_paint_matches_plaster_on_the_room_side(self):
        # Face a 4.00 x 2.85 = 11.40, less D1 0.90 x 2.10 = 1.89 (one-face band, taken on face a) -> 9.51
        self.assertEqual(self.q["paint.interior.emulsion"], Decimal("9.51"))

    def test_no_dado(self):
        self.assertNotIn("dado.ceramic.glazed", self.q)


class ToiletTests(SimpleTestCase):
    """
    Toilet 1.50 x 2.00: a 115 partition (face a, 2.00 m along the toilet) with door 0.75 x 2.10, and an
    external 230 wall (internal face a, 1.50 m along the toilet) with a ventilator 0.60 x 0.45, sill 1.80.
    Walls 2.85 high. Toilet set: anti-skid floor, dado 0-2.10, paint from 2.10, no skirting.
    """

    def setUp(self):
        self.draft = run(
            room("wc", "toilet", 1.5, 2.0),
            faced_wall("p1", rooms_a=[("wc", 2.0, ["dt"])], length=2.0, thickness=0.115),
            faced_wall("x1", rooms_a=[("wc", 1.5, ["v1"])], length=1.5, faces=(INTERIOR, EXTERIOR)),
            opening("dt", "door", 0.75, 2.1, host="p1"),
            opening("v1", "window", 0.6, 0.45, sill=1.8, host="x1"),
        )
        self.q = quantities(self.draft)

    def test_anti_skid_floor(self):
        # 1.50 x 2.00 = 3.00, add 0.5 x 0.75 x 0.115 = 0.043 -> 0.04. Total 3.04
        self.assertEqual(self.q["flooring.ceramic.antiskid"], Decimal("3.04"))
        self.assertNotIn("flooring.vitrified", self.q)

    def test_dado(self):
        # p1: 2.00 x 2.10 = 4.20, less door 0.75 x 2.10 = 1.575 -> 1.58 (1.58 m2: one-face band, face a)
        # x1: 1.50 x 2.10 = 3.15; ventilator 0.27 m2 is under 0.5 m2: no deduction
        # 4.20 - 1.58 + 3.15 = 5.77
        self.assertEqual(self.q["dado.ceramic.glazed"], Decimal("5.77"))

    def test_paint_above_dado(self):
        # p1: 2.00 x (2.85 - 2.10) = 1.50; the door's top is at 2.10, nothing above the dado
        # x1: 1.50 x 0.75 = 1.125 -> 1.13. Total 2.63
        self.assertEqual(self.q["paint.interior.emulsion"], Decimal("2.63"))

    def test_no_skirting(self):
        self.assertFalse(any(k.startswith("skirting") for k in self.q))

    def test_external_face_gets_exterior_paint_from_the_wall(self):
        # x1 face b: 1.50 x 2.85 = 4.275 -> 4.28 (ventilator under 0.5 m2)
        self.assertEqual(self.q["paint.exterior.acrylic"], Decimal("4.28"))


class KitchenTests(SimpleTestCase):

    def test_dado_band_and_paint_above(self):
        # Kitchen dado 0.90-1.50, paint from 1.50. Wall face a 3.00 m along the kitchen, 2.85 high,
        # window 1.20 x 1.20, sill 0.90 (1.44 m2: one-face band, face a).
        # Dado: 3.00 x 0.60 = 1.80, less window 1.20 x (1.50 - 0.90) = 0.72 -> 1.08
        # Paint: 3.00 x 1.35 = 4.05, less window 1.20 x (2.10 - 1.50) = 0.72 -> 3.33
        q = quantities(run(
            room("kit", "kitchen", 3.0, 2.5),
            faced_wall("w1", rooms_a=[("kit", 3.0, ["wk"])], length=3.0),
            opening("wk", "window", 1.2, 1.2, sill=0.9),
        ))
        self.assertEqual(q["dado.ceramic.glazed"], Decimal("1.08"))
        self.assertEqual(q["paint.interior.emulsion"], Decimal("3.33"))
        self.assertFalse(any(k.startswith("skirting") for k in q))
        # floor 3.00 x 2.50 = 7.50; a window adds no doorway floor
        self.assertEqual(q["flooring.vitrified"], Decimal("7.50"))


class RoomRuleTests(SimpleTestCase):

    def test_columns_up_to_0_1_m2_not_deducted(self):
        # 12.00 gross; column part 0.069 m2 (230 x 300) stays, 0.25 m2 is deducted -> 11.75
        q = quantities(run(room("bed", "bedroom", 3.0, 4.0, cuts=(0.069, 0.25))))
        self.assertEqual(q["flooring.vitrified"], Decimal("11.75"))
        self.assertEqual(q["plaster.ceiling.6mm.cm13"], Decimal("11.75"))

    def test_outline_that_is_not_a_rectangle(self):
        # L-shaped room, area 10.50 from its outline (no L x B on the measurement sheet)
        draft = run(room("hall", "bedroom", area=10.5, perimeter=14.0))
        row = draft.line("flooring.vitrified").rows[0]
        self.assertEqual((row.length, row.breadth, row.quantity), (None, None, Decimal("10.50")))

    def test_false_ceiling_replaces_ceiling_plaster_and_paint(self):
        q = quantities(run(room("bed", "bedroom", 3.0, 4.0, false_ceiling=True)))
        self.assertEqual(q["false_ceiling.gypsum"], Decimal("12.00"))
        self.assertNotIn("plaster.ceiling.6mm.cm13", q)
        self.assertNotIn("paint.ceiling.emulsion", q)

    def test_open_terrace_has_no_finish_items(self):
        self.assertEqual(run(room("ter", "terrace", 5.0, 4.0)).lines, [])

    def test_balcony_floor_and_skirting_but_no_interior_paint_or_ceiling(self):
        # 1.20 x 3.00 = 3.60 anti-skid; skirting 2 x (1.20 + 3.00) = 8.40, ceramic
        q = quantities(run(room("bal", "balcony", 1.2, 3.0),
                           faced_wall("w1", rooms_a=[("bal", 3.0, [])], length=3.0, faces=(EXTERIOR, INTERIOR))))
        self.assertEqual(q["flooring.ceramic.antiskid"], Decimal("3.60"))
        self.assertEqual(q["skirting.ceramic"], Decimal("8.40"))
        self.assertNotIn("paint.interior.emulsion", q)
        self.assertNotIn("plaster.ceiling.6mm.cm13", q)

    def test_door_on_two_rooms_shares_its_doorway(self):
        # 115 partition between A (face a) and B (face b), door 0.90: each room adds 0.5 x 0.90 x 0.115 = 0.05
        # A 3.00 x 3.00 = 9.00 + 0.05, B 3.00 x 2.00 = 6.00 + 0.05 -> 15.10
        q = quantities(run(room("a", "bedroom", 3.0, 3.0), room("b", "bedroom", 3.0, 2.0),
                           faced_wall("p", rooms_a=[("a", 3.0, ["d"])], rooms_b=[("b", 3.0, ["d"])], length=3.0,
                                      thickness=0.115),
                           opening("d", "door", 0.9, 2.1, host="p")))
        self.assertEqual(q["flooring.vitrified"], Decimal("15.10"))
        # skirting: A 12.00 - 0.90, B 10.00 - 0.90 -> 20.20
        self.assertEqual(q["skirting.vitrified"], Decimal("20.20"))

    def test_skirting_less_doors_only_not_windows(self):
        # French window, sill 0: deducted; window at 0.90 sill: not deducted. 14.00 - 1.50 = 12.50
        q = quantities(run(room("bed", "bedroom", 3.0, 4.0),
                           faced_wall("w1", rooms_a=[("bed", 4.0, ["fw", "wn"])], length=4.0),
                           opening("fw", "window", 1.5, 2.1, sill=0.0), opening("wn", "window", 1.0, 1.2, sill=0.9)))
        self.assertEqual(q["skirting.vitrified"], Decimal("12.50"))

    def test_doorway_gap_without_a_door_counts_like_a_door(self):
        # A wall stopping 0.90 short of a column (no door element): floor 12.00 + 0.5 x 0.90 x 0.23 = 0.10 -> 12.10,
        # skirting 14.00 - 0.90 = 13.10
        bed = room("bed", "bedroom", 3.0, 4.0)
        bed.props.gaps = [RoomGap(width=0.9, thickness=0.23)]
        q = quantities(run(bed))
        self.assertEqual((q["flooring.vitrified"], q["skirting.vitrified"]), (Decimal("12.10"), Decimal("13.10")))

    def test_room_without_faces_is_reported(self):
        draft = run(room("bed", "bedroom", 3.0, 4.0))
        self.assertTrue(any("no wall faces" in i.message for i in draft.issues))

    def test_threshold_share_is_a_rule(self):
        # Whole doorway to each room: 12.00 + 0.90 x 0.23 = 0.207 -> 0.21
        rules = rules_with(flooring={"threshold_share": 1.0})
        q = quantities(run(room("bed", "bedroom", 3.0, 4.0),
                           faced_wall("w1", rooms_a=[("bed", 4.0, ["d1"])], length=4.0),
                           opening("d1", "door", 0.9, 2.1), rules=rules))
        self.assertEqual(q["flooring.vitrified"], Decimal("12.21"))


class DoorWindowTests(SimpleTestCase):

    def test_one_count_line_per_mark_and_shutters_per_type(self):
        def door(uid, mark, material, width):
            el = opening(uid, "door", width, 2.1)
            el.props.mark, el.spec = mark, Spec(material=material)
            return el
        draft = run(wall(length=8.0), door("a", "D1", "flush_door", 1.0), door("b", "D1", "flush_door", 1.0),
                    door("c", "D2", "panel_door", 0.9))
        q = quantities(draft)
        self.assertEqual((q["doors.count.d1"], q["doors.count.d2"]), (Decimal("2"), Decimal("1")))
        # flush: 2 x 1.00 x 2.10 = 4.20; panel 0.90 x 2.10 = 1.89
        self.assertEqual((q["doors.shutter.flush_door"], q["doors.shutter.panel_door"]), (Decimal("4.20"), Decimal("1.89")))
        self.assertEqual(draft.line("doors.shutter.flush_door").description.split(" - ")[-1], "flush door")
        # frames: 2 x (2 x 2.10 + 1.00) + (2 x 2.10 + 0.90) = 10.40 + 5.10 = 15.50
        self.assertEqual(q["doors.frame"], Decimal("15.50"))

    def test_sunshade_only_when_switched_on(self):
        # (1.20 + 2 x 0.15) x 0.45 x 0.075 = 0.050625 -> 0.05
        w_on = opening("w1", "window", 1.2, 1.2, sill=0.9)
        w_on.spec = Spec(attrs={"sunshade": True})
        self.assertNotIn("concrete.sunshade.rcc", quantities(run(wall(), opening("w2", "window", 1.2, 1.2, sill=0.9))))
        self.assertEqual(quantities(run(wall(), w_on))["concrete.sunshade.rcc"], Decimal("0.05"))

    def test_plain_opening_gets_only_a_lintel(self):
        # (1.20 + 0.30) x 0.23 x 0.15 = 0.05175 -> 0.05
        q = quantities(run(wall(), opening("o1", "opening", 1.2, 2.1)))
        self.assertEqual(q["concrete.lintel.rcc"], Decimal("0.05"))
        self.assertFalse(any(k.startswith(("doors.", "windows.")) for k in q))


class ConfigTests(SimpleTestCase):

    def test_old_rule_sets_fall_back_to_system_rules_for_new_trades(self):
        old = [c for c in default_rule_configs() if c["trade"] in ("brickwork", "plaster")]
        rules = RuleSet.from_configs(old, fallback=default_rule_configs())
        self.assertIsInstance(rules.get("painting"), PaintingRule)

    def test_line_conditions_are_validated(self):
        with self.assertRaises(ValidationError):
            RecipeSpec(name="x", element_type="room", lines=[{
                "work_item_key": "k", "description": "d", "unit": "m2", "section": "s", "trade": "flooring",
                "measure": "room.floor_area", "when": {"spec.attrs.floor": {"like": "vit"}}}])

    def test_every_default_room_type_produces_valid_lines(self):
        for rt in SETTINGS.room_types:
            run(room("r", rt.key, 3.0, 3.0), recipes=default_recipes())
