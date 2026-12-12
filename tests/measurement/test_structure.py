"""
Structure (RCC / PCC) measures against hand calculations on a synthetic one-bay frame.

The frame: a 4.00 x 3.00 m grid (column centres), four 300 x 300 columns. Below plinth: four sloped footings
1.50 x 1.50 (0.45 deep, 0.25 at the edge, rising to 0.45 x 0.45), 1.20 m pedestals to the top of the plinth
beams, plinth beams 300 x 300 between pedestal faces (spans 3.70 and 2.70). Above: columns 2.85 m from the
floor to the underside of the slab, edge beams 300 x 450 under a 125 mm slab (slab on one side only), and a
slab panel to the outer faces of the beams (4.30 x 3.30) with a 1.00 x 0.80 shaft and a 0.30 x 0.30 pipe hole.

Rows are rounded half-up to 0.01 (sizes in mm), as for masonry. Defaults: IS 1200 rules version 3.
"""
from decimal import Decimal

from unittest import TestCase as SimpleTestCase

from measurement.engine.defaults import default_recipes, default_rule_configs, default_ruleset
from measurement.engine.engine import build_boq
from measurement.engine.rules import RuleSet
from core_bim.legacy.schema import Element, ElementGraph, Level, Q, SlabOpening, Spec, StructuralProps
from core_bim.legacy.view import ElementGraphView

LEVEL = Level(uid="L1", name="GF")
ALL = ("detected", "needs_review", "accepted", "edited", "manual")
CORNERS = ("1", "2", "3", "4")
# (beam suffix, span, the two corners it frames into)
SPANS = (("a", 3.70, "1", "2"), ("b", 3.70, "3", "4"), ("c", 2.70, "1", "4"), ("d", 2.70, "2", "3"))


def q(value):
    return Q(value=value)


def member(uid, kind, **props):
    return Element(uid=uid, type=kind, level=LEVEL.uid, name=uid.upper(), props=StructuralProps(**props),
                   spec=Spec(material="rcc"), status="accepted")


def footing(uid, **overrides):
    props = dict(mark="F1", length=q(1.5), width=q(1.5), depth=q(0.45), edge_depth=q(0.25), top_length=q(0.45),
                 top_width=q(0.45), grade="M20")
    return member(uid, "footing", **{**props, **overrides})


def column(uid, height=2.85, role="column", grade="M25", **overrides):
    props = dict(mark="C1", role=role, width=q(0.3), depth=q(0.3), height=q(height), grade=grade)
    return member(uid, "column", **{**props, **overrides})


def beam(uid, span, supports, depth=0.45, slab=0.125, slab_sides=1, role="beam", grade="M20"):
    return member(uid, "beam", mark="B1", role=role, width=q(0.3), depth=q(depth), length=q(span),
                  slab_thickness=q(slab) if slab else None, slab_sides=slab_sides if slab else None,
                  supports=list(supports), grade=grade)


def slab(uid="s1", **overrides):
    props = dict(mark="S1", length=q(4.3), width=q(3.3), area=q(14.19), thickness=q(0.125), over_beams=q(3.84),
                 over_supports=q(0.36), grade="M20",
                 openings=[SlabOpening(kind="shaft", area=0.8, perimeter=3.6),
                           SlabOpening(kind="pipe hole", area=0.09, perimeter=1.2)])
    return member(uid, "slab", **{**props, **overrides})


def frame():
    els = [footing(f"f{c}") for c in CORNERS]
    els += [column(f"p{c}", height=1.2, role="pedestal", grade="M20", mark="P1") for c in CORNERS]
    els += [beam(f"pb{s}", span, (f"p{a}", f"p{b}"), depth=0.3, slab=None, role="plinth_beam")
            for s, span, a, b in SPANS]
    els += [column(f"c{c}") for c in CORNERS]
    els += [beam(f"b{s}", span, (f"c{a}", f"c{b}")) for s, span, a, b in SPANS]
    return els + [slab()]


def run(*elements, rules=None):
    graph = ElementGraph(project="t", levels=[LEVEL], elements=list(elements))
    return build_boq(ElementGraphView.from_graph(graph, ALL), default_recipes(), rules or default_ruleset())


def rules_with(**overrides):
    configs = default_rule_configs()
    for cfg in configs:
        cfg.update(overrides.get(cfg["trade"], {}))
    return RuleSet.from_configs(configs)


def qty(draft, key):
    return draft.line(key).quantity


class OneBayFrameTests(SimpleTestCase):
    def setUp(self):
        self.draft = run(*frame())

    def test_footing_concrete_sloped_top(self):
        # base 1.50 x 1.50 x 0.25 = 0.5625 -> 0.56; slope h = 0.20: A1 = 2.25, A2 = 0.2025,
        # Am = 0.975 x 0.975 = 0.950625, (A1 + A2 + 4 Am) / 6 = 6.255 / 6 = 1.0425 -> 1.043 x 0.20 = 0.2086 -> 0.21.
        # 0.77 each x 4 = 3.08
        line = self.draft.line("concrete.rcc.footing.m20")
        self.assertEqual(line.quantity, Decimal("3.08"))
        self.assertEqual([r.quantity for r in line.rows[:2]], [Decimal("0.56"), Decimal("0.21")])

    def test_pcc_bed(self):
        # (1.50 + 2 x 0.075)^2 x 0.075 = 1.65 x 1.65 x 0.075 = 0.2042 -> 0.20, x 4 = 0.80
        self.assertEqual(qty(self.draft, "concrete.pcc.footing_bed"), Decimal("0.80"))

    def test_footing_formwork_vertical_sides_only(self):
        # sides 2 x (1.50 + 1.50) = 6.00 x edge 0.25 = 1.50; the slope rises 0.20 over 0.525 (flatter than 1:1),
        # so it isn't formed. x 4 = 6.00
        self.assertEqual(qty(self.draft, "formwork.footing"), Decimal("6.00"))

    def test_pedestals(self):
        # 0.30 x 0.30 x 1.20 = 0.108 -> 0.11, x 4 = 0.44
        self.assertEqual(qty(self.draft, "concrete.rcc.pedestal.m20"), Decimal("0.44"))

    def test_plinth_beams_full_depth(self):
        # no slab: 3.70 x 0.30 x 0.30 = 0.333 -> 0.33 (x2), 2.70 x 0.30 x 0.30 = 0.243 -> 0.24 (x2) = 1.14
        self.assertEqual(qty(self.draft, "concrete.rcc.plinth_beam.m20"), Decimal("1.14"))

    def test_columns_to_underside_of_slab(self):
        # 0.30 x 0.30 x 2.85 = 0.2565 -> 0.26, x 4 = 1.04 (through the beams: they stop at the column faces)
        line = self.draft.line("concrete.rcc.column.m25")
        self.assertEqual(line.quantity, Decimal("1.04"))
        self.assertIn("M25", line.description)

    def test_beams_below_the_slab(self):
        # depth below the slab 0.45 - 0.125 = 0.325: 3.70 x 0.30 x 0.325 = 0.36075 -> 0.36 (x2),
        # 2.70 x 0.30 x 0.325 = 0.26325 -> 0.26 (x2) = 1.24
        self.assertEqual(qty(self.draft, "concrete.rcc.beam.m20"), Decimal("1.24"))

    def test_slab_over_beams_less_shaft(self):
        # 4.30 x 3.30 x 0.125 = 1.77375 -> 1.77; less shaft 0.80 x 0.125 = 0.10; the 0.09 m2 pipe hole is
        # under 0.1 m2, not deducted. Net 1.67
        line = self.draft.line("concrete.rcc.slab.m20")
        self.assertEqual(line.quantity, Decimal("1.67"))
        self.assertEqual(sum(1 for r in line.rows if r.is_deduction), 1)

    def test_total_rcc(self):
        # 3.08 + 0.44 + 1.14 + 1.04 + 1.24 + 1.67 = 8.61
        rcc = sum((ln.quantity for ln in self.draft.lines if ln.work_item_key.startswith("concrete.rcc.")
                   and not ln.work_item_key.startswith("concrete.rcc.lintel")), Decimal(0))
        self.assertEqual(rcc, Decimal("8.61"))

    def test_column_formwork_less_beam_ends(self):
        # pedestal: 4 x 0.30 = 1.20 x 1.20 = 1.44, less two plinth beam ends 0.30 x 0.30 = 0.09 each = 1.26 (x4)
        # column: 1.20 x 2.85 = 3.42, less two beam ends 0.30 x 0.325 = 0.0975 -> 0.10 each = 3.22 (x4)
        # 5.04 + 12.88 = 17.92
        line = self.draft.line("formwork.column")
        self.assertEqual(line.quantity, Decimal("17.92"))
        ends = [r for r in line.rows if r.is_deduction]
        self.assertEqual(len(ends), 16)
        self.assertTrue(all(r.element_uid.startswith(("b", "pb")) for r in ends))

    def test_beam_formwork(self):
        # edge beams: inner side 0.325 + outer side to the slab top 0.45 + soffit 0.30 = 1.075:
        #   3.70 x 1.075 = 3.9775 -> 3.98 (x2), 2.70 x 1.075 = 2.9025 -> 2.90 (x2) = 13.76
        # plinth beams, sides only 2 x 0.30 = 0.60: 3.70 x 0.60 = 2.22 (x2), 2.70 x 0.60 = 1.62 (x2) = 7.68
        # 13.76 + 7.68 = 21.44
        self.assertEqual(qty(self.draft, "formwork.beam"), Decimal("21.44"))

    def test_slab_formwork(self):
        # soffit 4.30 x 3.30 = 14.19, less over beams 0.30 x 12.80 = 3.84, less over columns 4 x 0.09 = 0.36
        # (= the clear 3.70 x 2.70 = 9.99), less the shaft 0.80 (over 0.4 m2), plus its edges 3.60 x 0.125 = 0.45.
        # The pipe hole (0.09 m2) is neither deducted nor its edges added. 9.99 - 0.80 + 0.45 = 9.64
        self.assertEqual(qty(self.draft, "formwork.slab"), Decimal("9.64"))

    def test_steel_estimate(self):
        # from each element's measured concrete: footings 0.77 x 80 = 61.6 (x4) = 246.4; pedestals
        # 0.11 x 180 = 19.8 (x4) = 79.2; plinth beams (0.33 x 2 + 0.24 x 2) x 120 = 136.8; columns
        # 0.26 x 180 = 46.8 (x4) = 187.2; beams (0.36 x 2 + 0.26 x 2) x 150 = 186.0; slab 1.67 x 90 = 150.3.
        # Total 985.9 kg
        line = self.draft.line("steel.reinforcement")
        self.assertEqual(line.quantity, Decimal("985.9"))
        self.assertEqual(line.unit, "kg")
        self.assertIn("estimated", line.description)
        self.assertEqual(len(line.rows), 21)   # one per element: 4 footings, 4 pedestals, 4 + 4 beams, 4 columns, 1 slab

    def test_sections_and_order(self):
        sections = []
        for ln in self.draft.lines:
            if ln.section not in sections:
                sections.append(ln.section)
        self.assertEqual(sections, ["Concrete", "Formwork", "Reinforcement"])
        self.assertEqual(self.draft.line("concrete.pcc.footing_bed").item_no, "1.1")

    def test_no_warnings(self):
        self.assertEqual([i.message for i in self.draft.issues if i.severity == "warning"], [])

    def test_rows_trace_to_elements(self):
        line = self.draft.line("concrete.rcc.beam.m20")
        self.assertEqual([r.element_uid for r in line.rows], ["ba", "bb", "bc", "bd"])


class ConventionTests(SimpleTestCase):
    def test_beams_full_depth_moves_concrete_from_slab_to_beams(self):
        # beams full depth 0.45: 3.70 x 0.30 x 0.45 = 0.4995 -> 0.50 (x2), 2.70 x 0.135 = 0.3645 -> 0.36 (x2) = 1.72;
        # slab less over beams 3.840 x 0.125 = 0.48: 1.77 - 0.48 - 0.10 = 1.19. Beams + slab 2.91 either way.
        draft = run(*frame(), rules=rules_with(concrete={"beams_below_slab": False}))
        self.assertEqual(qty(draft, "concrete.rcc.beam.m20"), Decimal("1.72"))
        self.assertEqual(qty(draft, "concrete.rcc.slab.m20"), Decimal("1.19"))
        default = run(*frame())
        self.assertEqual(qty(default, "concrete.rcc.beam.m20") + qty(default, "concrete.rcc.slab.m20"),
                         Decimal("2.91"))

    def test_interior_beam_formed_below_slab_both_sides(self):
        # slab both sides: 2 x 0.325 + 0.30 = 0.95 x 4.00 = 3.80
        draft = run(beam("b1", 4.0, (), slab_sides=None))
        self.assertEqual(qty(draft, "formwork.beam"), Decimal("3.80"))

    def test_hidden_beam_within_the_slab(self):
        # HB1 0.30 x 0.125 under a 0.126 slab: no concrete below the slab, soffit only 0.30 x 3.00 = 0.90,
        # nothing off the column (2 x 0.6 x 2.85 = 3.42); full depth 3.00 x 0.30 x 0.125 = 0.1125 -> 0.11
        draft = run(column("c1"), beam("hb", 3.0, ("c1",), depth=0.125, slab=0.126, slab_sides=2))
        self.assertFalse(any(ln.work_item_key.startswith("concrete.rcc.beam") for ln in draft.lines))
        self.assertEqual(qty(draft, "formwork.beam"), Decimal("0.90"))
        self.assertEqual(qty(draft, "formwork.column"), Decimal("3.42"))
        full = run(beam("hb", 3.0, (), depth=0.125, slab=0.126, slab_sides=2),
                   rules=rules_with(concrete={"beams_below_slab": False}))
        self.assertEqual(qty(full, "concrete.rcc.beam.m20"), Decimal("0.11"))

    def test_beam_ends_not_deducted_when_rule_off(self):
        draft = run(column("c1"), beam("b1", 3.7, ("c1",)),
                    rules=rules_with(formwork={"column_deduct_beam_ends": False}))
        self.assertEqual(qty(draft, "formwork.column"), Decimal("3.42"))

    def test_round_column(self):
        # dia 0.30: pi/4 x 0.09 = 0.0707 -> 0.071 x 3.00 = 0.213 -> 0.21; formwork pi x 0.30 = 0.94 x 3.00 = 2.82
        draft = run(column("c1", height=3.0, shape="round", width=None, depth=None, diameter=q(0.3)))
        self.assertEqual(qty(draft, "concrete.rcc.column.m25"), Decimal("0.21"))
        self.assertEqual(qty(draft, "formwork.column"), Decimal("2.82"))

    def test_steep_footing_slope_is_formed(self):
        # 1.00 x 1.00, 0.60 deep, 0.20 at the edge, top 0.40 x 0.40: rise 0.40 over 0.30 (steeper than 1:1).
        # sides 4.00 x 0.20 = 0.80; each sloped face (1.00 + 0.40) / 2 = 0.70 x slant 0.50 = 0.35, 4 faces = 1.40.
        draft = run(footing("f1", length=q(1.0), width=q(1.0), depth=q(0.6), edge_depth=q(0.2), top_length=q(0.4),
                            top_width=q(0.4)))
        self.assertEqual(qty(draft, "formwork.footing"), Decimal("2.20"))

    def test_flat_footing(self):
        # 1.20 x 1.20 x 0.30 = 0.432 -> 0.43; formwork 4.80 x 0.30 = 1.44
        draft = run(footing("f1", length=q(1.2), width=q(1.2), depth=q(0.3), edge_depth=None))
        self.assertEqual(qty(draft, "concrete.rcc.footing.m20"), Decimal("0.43"))
        self.assertEqual(qty(draft, "formwork.footing"), Decimal("1.44"))

    def test_footing_that_is_not_a_rectangle(self):
        # outline 1.80 m2, perimeter 5.3211 m, 400 thick: 1.800 x 0.400 = 0.72; formwork 5.32 x 0.40 = 2.128 -> 2.13;
        # PCC (1.80 + 5.3211 x 0.075 + 4 x 0.075^2) = 2.222 x 0.075 = 0.1667 -> 0.17
        draft = run(footing("f1", length=None, width=None, edge_depth=None, area=q(1.8), perimeter=q(5.3211),
                            depth=q(0.4)))
        self.assertEqual(qty(draft, "concrete.rcc.footing.m20"), Decimal("0.72"))
        self.assertEqual(qty(draft, "formwork.footing"), Decimal("2.13"))
        self.assertEqual(qty(draft, "concrete.pcc.footing_bed"), Decimal("0.17"))

    def test_sloped_footing_without_top_size_is_measured_flat(self):
        draft = run(footing("f1", top_length=None, top_width=None))
        # 1.50 x 1.50 x 0.45 = 1.0125 -> 1.01
        self.assertEqual(qty(draft, "concrete.rcc.footing.m20"), Decimal("1.01"))
        self.assertTrue(any("no top size" in i.message for i in draft.issues))

    def test_element_steel_rate_overrides_table(self):
        # 0.26 m3 x 220 kg/m3 = 57.2
        draft = run(column("c1", steel_kg_per_m3=220))
        self.assertEqual(qty(draft, "steel.reinforcement"), Decimal("57.2"))

    def test_steel_follows_the_concrete_convention(self):
        # beam full depth 0.50 m3 x 150 = 75.0 (below the slab: 0.36 x 150 = 54.0)
        el = beam("b1", 3.7, ())
        self.assertEqual(qty(run(el), "steel.reinforcement"), Decimal("54.0"))
        self.assertEqual(qty(run(el, rules=rules_with(concrete={"beams_below_slab": False})),
                             "steel.reinforcement"), Decimal("75.0"))


class StairTests(SimpleTestCase):
    def test_stair_flight(self):
        # 1.00 wide, going 3.00, rise 1.50, waist 0.15, 10 risers (tread 0.30, riser 0.15):
        # waist sqrt(9 + 2.25) = 3.354 -> 3.35 x 1.00 x 0.15 = 0.5025 -> 0.50; steps 10 x 1.00 x 0.30 x 0.075
        # = 0.225 -> 0.23. Concrete 0.73. Formwork soffit 3.35 x 1.00 = 3.35, risers 10 x 1.00 x 0.15 = 1.50: 4.85.
        # Steel 0.73 x 100 = 73.0
        draft = run(member("st1", "stair", width=q(1.0), length=q(3.0), height=q(1.5), thickness=q(0.15), risers=10,
                           grade="M20"))
        self.assertEqual(qty(draft, "concrete.rcc.stair.m20"), Decimal("0.73"))
        self.assertEqual(qty(draft, "formwork.stair"), Decimal("4.85"))
        self.assertEqual(qty(draft, "steel.reinforcement"), Decimal("73.0"))

    def test_stair_without_risers_warns(self):
        draft = run(member("st1", "stair", width=q(1.0), length=q(3.0), height=q(1.5), thickness=q(0.15), grade="M20"))
        self.assertEqual(qty(draft, "concrete.rcc.stair.m20"), Decimal("0.50"))
        self.assertTrue(any("risers" in i.message for i in draft.issues))


class MissingDataTests(SimpleTestCase):
    def test_plan_column_without_height_is_skipped_quietly(self):
        # columns found on architectural plans (room cuts) have no height: no recipe, no lines, no warning
        el = Element.model_validate({"type": "column", "level": "L1", "name": "Column 1", "status": "accepted",
                                     "props": {"width": 0.23, "depth": 0.3}})
        self.assertIsInstance(el.props, StructuralProps)
        self.assertEqual(el.props.width.value, 0.23)
        draft = run(el)
        self.assertEqual(draft.lines, [])
        self.assertEqual(draft.issues, [])

    def test_beam_without_depth_is_reported(self):
        draft = run(member("b1", "beam", width=q(0.23), length=q(3.0), grade="M20"))
        self.assertEqual(draft.lines, [])
        self.assertTrue(any("no depth" in i.message for i in draft.issues))

    def test_slab_without_support_areas_notes_it(self):
        draft = run(slab(over_beams=None, over_supports=None, openings=[]))
        # whole panel 14.19 m2 as soffit
        self.assertEqual(qty(draft, "formwork.slab"), Decimal("14.19"))
        self.assertTrue(any("whole panel" in i.message for i in draft.issues))

    def test_slab_outline_not_a_rectangle(self):
        # area 10.5 m2 x 0.15 = 1.575 -> 1.58 (no L x B; the area is in the row text)
        draft = run(slab(length=None, width=None, area=q(10.5), thickness=q(0.15), openings=[]))
        line = draft.line("concrete.rcc.slab.m20")
        self.assertEqual(line.quantity, Decimal("1.58"))
        self.assertIn("10.500 m2", line.rows[0].description)

    def test_defaulted_depth_is_noted(self):
        el = beam("b1", 3.7, ())
        el.props.depth = Q(value=0.45, origin="project_default")
        draft = run(el)
        self.assertTrue(any("depth taken from project defaults" in i.message for i in draft.issues))

    def test_old_rule_set_falls_back_to_system_structure_rules(self):
        # an organisation rule set cloned before version 3 has no concrete / formwork / steel rules
        old = [c for c in default_rule_configs() if c["trade"] not in ("concrete", "formwork", "steel")]
        rules = RuleSet.from_configs(old, fallback=default_rule_configs())
        self.assertEqual(qty(run(*frame(), rules=rules), "formwork.slab"), Decimal("9.64"))
