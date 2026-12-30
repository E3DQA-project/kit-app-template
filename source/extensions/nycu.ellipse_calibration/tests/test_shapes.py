import math
import tempfile
import unittest
from pathlib import Path

from nycu.ellipse_calibration.model import Orbit, fit_walk, load, payload, save
from nycu.ellipse_calibration.robust import fit_robust
from nycu.ellipse_calibration.shapes import fit_shape


def radial_power(o, point):
    x, y = point[0] - o.cx, point[1] - o.cy
    c, s = math.cos(math.radians(o.heading)), math.sin(math.radians(o.heading))
    return abs((x * c + y * s) / o.a) ** o.n + abs((y * c - x * s) / o.b) ** o.n


class ShapeTests(unittest.TestCase):
    def test_geometry(self):
        for n in (1, 1.65, 2, 4, 8):
            o = Orbit(a=2, b=5, heading=143, phase=13, direction=-1, n=n)
            for i in range(o.count):
                self.assertAlmostEqual(radial_power(o, o.xy(i)), 1)
                self.assertLess(math.dist(o.xy(i), o.canonical().xy(i)), 1e-10)
        self.assertAlmostEqual(Orbit(n=1).area, 24)
        self.assertAlmostEqual(Orbit().area, 12 * math.pi)
        for n in (0.99, 8.01, math.nan, True):
            with self.assertRaises(ValueError):
                Orbit(n=n).canonical()

    def test_formats(self):
        with tempfile.TemporaryDirectory() as folder:
            for n, version in [(2, 1), (1.7, 2), (8, 2)]:
                o = Orbit(n=n)
                data = payload(o, {})
                self.assertEqual(data["schema"], version)
                self.assertEqual("n" in data["orbit"], version == 2)
                path = Path(folder) / str(n)
                save(path, data)
                self.assertEqual(load(path, {}), o)

    def test_auto_and_fixed(self):
        o = Orbit(cx=12, cy=-3, heading=27, n=8, count=80)
        points = [o.xy(i) for i in range(o.count)]
        ellipse = fit_walk(points, o)
        self.assertEqual(ellipse.n, 2)
        self.assertEqual(ellipse, fit_shape(points, Orbit(count=80), "Superellipse"))
        auto = fit_shape(iter(points), o, "Auto")
        self.assertGreater(auto.n, 2)
        self.assertLess(auto.area, 0.9 * ellipse.area)
        fixed = fit_shape(points, Orbit(n=4.3), "Superellipse")
        self.assertEqual(fixed.n, 4.3)
        for result in (auto, fixed):
            self.assertLessEqual(
                max(radial_power(result, p) for p in points),
                1.03 ** (-result.n) + 1e-10,
            )

    def test_robust(self):
        o = Orbit(n=4, count=100)
        points = [o.xy(i) for i in range(o.count)] + [(200, -300)]
        for mode in ("Auto", "Superellipse"):
            fitted, coverage = fit_robust([(1, points)], o, 95, mode)
            self.assertLess(fitted.a, 5)
            self.assertGreaterEqual(coverage, 0.95)
            self.assertAlmostEqual(
                coverage,
                sum(radial_power(fitted, p) <= 1 for p in points) / len(points),
            )
