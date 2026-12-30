import math
import unittest

from nycu.ellipse_calibration.model import Orbit, fit_walk
from nycu.ellipse_calibration.robust import fit_robust, _weighted_positions


class RobustTests(unittest.TestCase):
    def test_detour(self):
        orbit = Orbit(height=1.25, heading=35, phase=12, fps=24)
        loop = [orbit.xy(i) for i in range(orbit.count)]
        points = loop + [(10 + i, 20 + i) for i in range(8)]
        full = fit_walk(points, orbit)
        fit, coverage = fit_robust([(1, points)], orbit)
        self.assertGreater(full.a, 3 * fit.a)
        self.assertGreaterEqual(coverage, 0.95)
        self.assertLess(coverage, 1)
        self.assertAlmostEqual(fit.a, orbit.a * 1.03, delta=0.04)
        self.assertEqual((fit.height, fit.phase, fit.fps), (1.25, 12, 24))

    def test_weight(self):
        weights = _weighted_positions(
            [(1, [(0, 0)] * 500), (1, [(1, 1)]), (2, [(2, 2), (3, 3)])]
        )
        self.assertEqual(set(weights.values()), {0.25})

    def test_degenerate(self):
        for pts in (
            [],
            [(0, 0)] * 30,
            [(i, 0) for i in range(50)],
            [(i, i % 3) for i in range(20)] + [(math.nan, 1)],
        ):
            with self.assertRaises(ValueError):
                fit_robust([(0, pts)], Orbit())

    def test_order_and_coverage(self):
        points = [(x, y) for x in range(21) for y in range(10)]
        for keep in (90, 95, 99):
            fit, coverage = fit_robust([(1, points)], Orbit(), keep)
            self.assertGreaterEqual(coverage, keep / 100 - 1e-10)
            self.assertEqual(
                (fit, coverage), fit_robust([(1, points[::-1])], Orbit(), keep)
            )
