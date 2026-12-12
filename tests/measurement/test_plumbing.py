"""
Plumbing and septic tank measures against hand counts (DESIGN.md §16.5d).

The layout, ground floor:
- Toilet 1: the toilet type's kit (WC, basin, wall mixer, health faucet, bib tap, floor trap, geyser).
- Toilet 2: a powder room whose kit the reviewer changed to a WC and a basin (kit_own).
- Kitchen: the kitchen type's kit (a sink).
- Toilet 3: a WC and a basin drawn in it on the plan (its kit isn't counted).
- Bedroom: no kit.
Pipes are the rule's allowances per fitting (cold 3 m, hot 3 m, waste 2 m, soil 2.5 m) unless drawn.
"""
from decimal import Decimal

from unittest import TestCase as SimpleTestCase

from measurement.engine.defaults import default_recipes, default_ruleset
from measurement.engine.engine import build_boq
from core_bim.legacy.schema import Element, ElementGraph, Level, MepProps, Q, RoomProps, Spec, TankProps
from core_bim.legacy.view import ElementGraphView
from core_bim.legacy.project_settings import ProjectSettings

LEVEL = Level(uid="L1", name="GF")
ALL = ("detected", "needs_review", "accepted", "edited", "manual")
SETTINGS = ProjectSettings()


def room(uid, name, room_type, **attrs):
    return Element(uid=uid, type="room", level=LEVEL.uid, name=name,
                   props=RoomProps(name=name, area=Q(value=4.0), perimeter=Q(value=8.0),
                                   length=Q(value=2.0), breadth=Q(value=2.0)),
                   spec=Spec(attrs={**SETTINGS.room_type(room_type).attrs(), **attrs}), status="accepted")


def fitting(uid, kind, **props):
    return Element(uid=uid, type="fixture", level=LEVEL.uid, name=uid.upper(),
                   props=MepProps(system="plumbing", kind=kind, **props), status="accepted")


def pipe(uid, kind, length, vertical=None, **props):
    return Element(uid=uid, type="run", level=LEVEL.uid, name=uid.upper(),
                   props=MepProps(system="plumbing", kind=kind, length=Q(value=length),
                                  vertical=Q(value=vertical) if vertical else None, **props), status="accepted")


def layout():
    return [
        room("t1", "TOILET 1", "toilet"),
        room("t2", "POWDER", "toilet", kit_own=True, fix_wall_mixer=0, fix_health_faucet=0, fix_tap=0,
             fix_floor_trap=0, fix_geyser=0),
        room("k1", "KITCHEN", "kitchen"),
        room("t3", "TOILET 3", "toilet"),
        room("b1", "BEDROOM", "bedroom"),
        fitting("wc3", "wc", room_uid="t3"), fitting("wb3", "basin", room_uid="t3"),
    ]


def typical_toilets():
    """A typical detail drawing two toilets side by side: its fittings and pipes."""
    t = dict(typical="toilet", typical_rooms=2, view="s9:0")
    return [fitting("d-wc1", "wc", **t), fitting("d-wc2", "wc", **t), fitting("d-wb1", "basin", **t),
            fitting("d-wb2", "basin", **t), fitting("d-wm1", "wall_mixer", **t), fitting("d-wm2", "wall_mixer", **t),
            fitting("d-t1", "tap", **t), fitting("d-t2", "tap", **t), fitting("d-t3", "tap", **t),
            fitting("d-ft1", "floor_trap", **t), fitting("d-ft2", "floor_trap", **t), fitting("d-g1", "geyser", **t),
            pipe("d-cw", "cold_water", 10.0, **t), pipe("d-hw", "hot_water", 3.0, **t),
            pipe("d-ww", "waste", 6.0, **t)]


def build(*elements):
    graph = ElementGraph(project="t", levels=[LEVEL], elements=list(elements))
    return build_boq(ElementGraphView.from_graph(graph, ALL), default_recipes(), default_ruleset())


def qty(draft, key):
    return draft.line(key).quantity


def keys(draft):
    return {ln.work_item_key for ln in draft.lines}


class RoomKitTests(SimpleTestCase):
    def setUp(self):
        self.draft = build(*layout())

    def test_fittings_from_kits_and_drawn_fittings(self):
        # WC: toilet 1's kit + the powder room's + the one drawn in toilet 3 = 3; basins the same
        self.assertEqual(qty(self.draft, "plumbing.wc"), Decimal("3"))
        self.assertEqual(qty(self.draft, "plumbing.basin"), Decimal("3"))
        self.assertEqual(qty(self.draft, "plumbing.sink"), Decimal("1"))
        for key in ("wall_mixer", "health_faucet", "tap", "floor_trap", "geyser"):
            self.assertEqual(qty(self.draft, f"plumbing.{key}"), Decimal("1"), key)
        line = self.draft.line("plumbing.wc")
        self.assertEqual(line.section, "Plumbing")
        self.assertEqual(line.unit, "nos")
        self.assertEqual({r.element_uid for r in line.rows}, {"t1", "t2", "wc3"})
        self.assertIn("GF - TOILET 1: 1 wc (room type kit)", [r.description for r in line.rows])
        self.assertIn("GF - POWDER: 1 wc (its own kit)", [r.description for r in line.rows])

    def test_pipe_allowances(self):
        # cold: toilet 1 six outlets x 3 = 18, powder room 2 x 3 = 6, kitchen 3, toilet 3's two drawn fittings 6 = 33
        self.assertEqual(qty(self.draft, "plumbing.pipe.cold_water"), Decimal("33.00"))
        # hot: toilet 1's wall mixer and geyser, 2 x 3
        self.assertEqual(qty(self.draft, "plumbing.pipe.hot_water"), Decimal("6.00"))
        # waste: toilet 1 basin + floor trap 4, powder 2, kitchen 2, toilet 3's basin 2 = 10
        self.assertEqual(qty(self.draft, "plumbing.pipe.waste"), Decimal("10.00"))
        # soil: three WCs x 2.5
        self.assertEqual(qty(self.draft, "plumbing.pipe.soil"), Decimal("7.50"))
        rows = self.draft.line("plumbing.pipe.cold_water").rows
        self.assertIn("GF - TOILET 1: allowance for 1 wall mixer", [r.description for r in rows])

    def test_a_room_with_fittings_drawn_in_it_has_no_kit(self):
        uids = {r.element_uid for ln in self.draft.lines if ln.trade == "plumbing" for r in ln.rows}
        self.assertNotIn("t3", uids)
        self.assertNotIn("b1", uids)
        self.assertTrue(any(i.element_uid == "t3" and "drawn in it" in i.message for i in self.draft.issues))


class TypicalDetailTests(SimpleTestCase):
    def setUp(self):
        self.draft = build(*layout(), *typical_toilets())

    def test_the_detail_gives_the_kit_per_room(self):
        # per toilet: 2 WC / 2 rooms = 1, 3 taps / 2 = 1.5 -> 2, 1 geyser / 2 = 0.5 -> 1, no health faucet.
        # Toilet 1 takes it; the powder room keeps its own kit; toilet 3 has its fittings drawn
        self.assertEqual(qty(self.draft, "plumbing.wc"), Decimal("3"))
        self.assertEqual(qty(self.draft, "plumbing.tap"), Decimal("2"))
        self.assertEqual(qty(self.draft, "plumbing.geyser"), Decimal("1"))
        self.assertNotIn("plumbing.health_faucet", keys(self.draft))
        rows = self.draft.line("plumbing.tap").rows
        self.assertEqual(rows[0].description, "GF - TOILET 1: 2 tap (typical detail: 2 basin, 2 floor trap, 1 geyser, "
                                              "3 tap, 2 wall mixer, 2 wc for 2 rooms)")

    def test_pipes_drawn_per_room_plus_rises(self):
        # toilet 1 cold: 10.00 / 2 = 5.00 + 6 outlets (wc, basin, mixer, 2 taps, geyser) x 0.5 = 8.00;
        # + powder 6 + kitchen 3 + toilet 3 6 = 23.00
        self.assertEqual(qty(self.draft, "plumbing.pipe.cold_water"), Decimal("23.00"))
        # hot: 3.00 / 2 = 1.50 + 2 outlets x 0.5 = 2.50
        self.assertEqual(qty(self.draft, "plumbing.pipe.hot_water"), Decimal("2.50"))
        # waste: 6.00 / 2 = 3.00 + 2 outlets x 0.3 = 3.60; + powder 2 + kitchen 2 + toilet 3 2 = 9.60
        self.assertEqual(qty(self.draft, "plumbing.pipe.waste"), Decimal("9.60"))
        # soil isn't drawn on the detail: the allowance, 3 x 2.5
        self.assertEqual(qty(self.draft, "plumbing.pipe.soil"), Decimal("7.50"))

    def test_detail_elements_are_not_counted_themselves(self):
        uids = {r.element_uid for ln in self.draft.lines for r in ln.rows}
        self.assertFalse({e.uid for e in typical_toilets()} & uids)


class DrawnPipesTests(SimpleTestCase):
    def test_a_layout_that_draws_a_pipe_replaces_the_allowance_on_its_level(self):
        draft = build(fitting("wc", "wc"), fitting("wb", "basin"), pipe("cw", "cold_water", 6.40, 1.20),
                      pipe("x", "gas", 2.0))
        # cold water drawn: 6.40 + 1.20; no allowance. Waste and soil aren't drawn: allowances 2 and 2.5
        self.assertEqual(qty(draft, "plumbing.pipe.cold_water"), Decimal("7.60"))
        self.assertEqual(qty(draft, "plumbing.pipe.waste"), Decimal("2.00"))
        self.assertEqual(qty(draft, "plumbing.pipe.soil"), Decimal("2.50"))
        self.assertTrue(any(i.element_uid == "x" and "gas" in i.message for i in draft.issues))


def tank(uid, kind, **sizes):
    return Element(uid=uid, type="tank", level=LEVEL.uid, name=uid.replace("_", " ").title(),
                   props=TankProps(kind=kind, **sizes), status="accepted")


def septic_and_pit():
    # Dr Kisku's detail, cover 120 for round numbers
    return [tank("septic_tank", "septic_tank", length=2.15, breadth=0.75, depth=1.8, wall_thickness=0.25,
                 base_thickness=0.15, base_offset=0.15, cover_thickness=0.12, manholes=1, manhole_size=0.5,
                 baffle_thickness=0.15, baffle_height=1.6),
            tank("soak_pit", "soak_pit", length=0.75, breadth=0.75, depth=1.8, wall_thickness=0.25,
                 cover_thickness=0.12, manholes=1, manhole_size=0.5, honeycomb_height=0.9, filling_depth=1.5,
                 pipe_length=2.0)]


class SepticTankTests(SimpleTestCase):
    def setUp(self):
        self.draft = build(*septic_and_pit())

    def test_excavation_and_base(self):
        # tank: (2.65 + 0.30) x (1.25 + 0.30) x (0.15 + 1.80 + 0.12) = 2.95 x 1.55 x 2.07 = 9.47;
        # pit: 1.25 x 1.25 x (1.80 + 0.12) = 3.00
        self.assertEqual(qty(self.draft, "septic.excavation"), Decimal("12.47"))
        # PCC 2.95 x 1.55 x 0.15 = 0.69; the pit has no base
        self.assertEqual(qty(self.draft, "septic.pcc"), Decimal("0.69"))

    def test_brickwork(self):
        # tank walls 2 x (2.15 + 0.75 + 0.50) = 6.80 x 0.25 x 1.80 = 3.06, baffle 0.75 x 0.15 x 1.60 = 0.18;
        # pit above the honeycomb 2 x (0.75 + 0.75 + 0.50) = 4.00 x 0.25 x 0.90 = 0.90
        self.assertEqual(qty(self.draft, "septic.brickwork"), Decimal("4.14"))
        self.assertEqual(qty(self.draft, "septic.honeycomb"), Decimal("0.90"))
        self.assertEqual(self.draft.line("septic.brickwork").section, "Septic Tank")

    def test_plaster_inside_the_tank(self):
        # walls 2 x (2.15 + 0.75) x 1.80 = 10.44, floor 2.15 x 0.75 = 1.61, baffle 2 x 0.75 x 1.60 = 2.40
        self.assertEqual(qty(self.draft, "septic.plaster"), Decimal("14.45"))

    def test_cover_slab(self):
        # tank 2.65 x 1.25 x 0.12 = 0.40 less 0.5 x 0.5 x 0.12 = 0.03 -> 0.37; pit 1.25 x 1.25 x 0.12 = 0.19 - 0.03
        self.assertEqual(qty(self.draft, "septic.cover.rcc"), Decimal("0.53"))
        # formwork: tank soffit 1.61 - 0.25 + edges 7.80 x 0.12 = 0.94 -> 2.30; pit 0.56 - 0.25 + 0.60 = 0.91
        self.assertEqual(qty(self.draft, "septic.cover.formwork"), Decimal("3.21"))
        # steel 0.37 x 90 = 33.3 and 0.16 x 90 = 14.4
        self.assertEqual(qty(self.draft, "septic.cover.steel"), Decimal("47.7"))
        self.assertEqual(qty(self.draft, "septic.manhole"), Decimal("2"))

    def test_soak_pit_filling_and_pipe(self):
        # 0.75 x 0.75 x 1.50 = 0.84; pipe 2.00
        self.assertEqual(qty(self.draft, "septic.filling"), Decimal("0.84"))
        self.assertEqual(qty(self.draft, "septic.pipe"), Decimal("2.00"))

    def test_missing_sizes_are_flagged(self):
        draft = build(tank("t", "septic_tank", length=2.0, breadth=1.0, manholes=1))
        self.assertNotIn("septic.brickwork", keys(draft))
        self.assertNotIn("septic.manhole", keys(draft))
        self.assertTrue(any("no depth, wall thickness" in i.message for i in draft.issues))
