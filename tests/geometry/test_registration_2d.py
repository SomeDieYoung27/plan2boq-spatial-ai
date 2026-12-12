"""Pure-NumPy 2D similarity registration tests ported from SiteMaster fit.py."""
import math
from unittest import TestCase as SimpleTestCase

from geometry.registration_2d.fit import (
    Transform, fit_walls, inside_wall, missing, moved_walls, rotation,
)
from synthetic_gen.fixtures.sample_services import (
    INNER, OTHER_WALLS, OUTER, PLAN_WALLS,
)


def moved(walls, tf: Transform):
    return moved_walls(walls, tf)


def close(test, tf: Transform, expected: Transform, places=3):
    for p in ((0, 0), (9, 0), (0, 8), (4, 6)):
        a, b = tf.apply(p), expected.apply(p)
        test.assertAlmostEqual(a[0], b[0], places=places, msg=p)
        test.assertAlmostEqual(a[1], b[1], places=places, msg=p)


class FitTests(SimpleTestCase):
    """The plan's walls are `PLAN_WALLS`; a layout's are the same walls moved by a known transform."""

    def layout(self, tf: Transform, walls=PLAN_WALLS):
        """The layout's walls (sheet metres) when the plan is drawn on it by `tf`, and the fit back."""
        return moved(walls, tf)

    def check(self, tf: Transform, src=None, dst=PLAN_WALLS):
        src = src if src is not None else self.layout(tf)
        fit = fit_walls(src, dst)
        self.assertIsNotNone(fit)
        self.assertTrue(fit.ok, fit.reason)
        # the fit takes the layout back onto the plan: plan point -> layout -> fit = the plan point
        back = tf.then(fit.transform)
        close(self, back, Transform())
        return fit

    def test_shifted(self):
        fit = self.check(Transform(t=(12.3, -4.7)))
        self.assertLess(fit.residual, 0.005)
        self.assertEqual((fit.walls_matched, fit.walls_of), (10, 10))
        self.assertFalse(fit.transform.mirrored)

    def test_turned_a_quarter_and_mirrored(self):
        turned = self.check(Transform(rotation(90).m, (14.0, 3.0)))
        self.assertAlmostEqual(turned.transform.rotation, -90.0, places=3)
        mirrored = self.check(Transform(rotation(0, mirror=True).m, (20.0, 1.0)))
        self.assertTrue(mirrored.transform.mirrored)

    def test_turned_off_square(self):
        self.check(Transform(rotation(7.5).m, (3.0, 2.0)))

    def test_drawn_at_another_scale(self):
        # the layout's scale was read as 1:50 but it is drawn at 1:75: everything on it is two thirds the size
        fit = self.check(Transform(rotation(0, scale=2 / 3).m, (1.0, 1.0)))
        self.assertAlmostEqual(fit.transform.scale, 1.5, places=3)

    def test_walls_missing_and_added(self):
        tf = Transform(t=(2.0, 2.0))
        src = self.layout(tf)
        del src[8]                                               # the inner wall at x = 6.5 isn't drawn behind
        src.append(moved([(1, 5, 3, 5, INNER)], tf)[0])          # a wall the plan doesn't have
        src.append(moved([(-3, -3, -3, 0, 0.6)], tf)[0])         # a pair of lines that isn't a wall
        fit = self.check(tf, src)
        back = moved(src, fit.transform)
        self.assertEqual(missing(PLAN_WALLS, back), [8])
        self.assertEqual(sorted(missing(back, PLAN_WALLS)), [9, 10])

    def test_symmetric_plan_is_taken_the_plans_way_round(self):
        box = [(0, 0, 6, 0, OUTER), (6, 0, 6, 4, OUTER), (6, 4, 0, 4, OUTER), (0, 4, 0, 0, OUTER), (3, 0, 3, 4, INNER)]
        fit = fit_walls(moved(box, Transform(t=(5, 5))), box)
        self.assertTrue(fit.ok, fit.reason)
        self.assertTrue(fit.tie_broken)
        self.assertFalse(fit.transform.mirrored)
        self.assertAlmostEqual(fit.transform.rotation, 0.0, places=3)
        self.assertAlmostEqual(fit.transform.t[0], -5.0, places=3)

    def test_a_plan_that_fits_in_two_places_is_doubtful(self):
        # a row of four equal rooms; the layout shows three of them: it fits one room along as well
        three = [(0, 0, 9, 0, OUTER), (9, 0, 9, 3, INNER), (9, 3, 0, 3, OUTER), (0, 3, 0, 0, OUTER),
                 (3, 0, 3, 3, INNER), (6, 0, 6, 3, INNER)]
        fit = fit_walls(moved(three, Transform(t=(2, 2))), OTHER_WALLS)
        self.assertFalse(fit.ok)
        self.assertIn("almost as well", fit.reason)

    def test_another_building_does_not_fit(self):
        fit = fit_walls(moved(OTHER_WALLS, Transform(t=(2, 2))), PLAN_WALLS)
        self.assertFalse(fit.ok)
        self.assertTrue(fit.reason)

    def test_walls_one_way_only(self):
        lines = [(0, y, 8, y, OUTER) for y in (0, 3, 6)]
        # nothing fixes the shift along them: no fit at all
        self.assertIsNone(fit_walls(moved(lines, Transform(t=(1, 1))), lines))

    def test_inside_a_wall(self):
        self.assertEqual(inside_wall((4.0, 5.0), PLAN_WALLS), 6)
        self.assertIsNone(inside_wall((4.09, 5.0), PLAN_WALLS))     # on the wall's face, as a switch board is
        self.assertIsNone(inside_wall((2.0, 2.0), PLAN_WALLS))
