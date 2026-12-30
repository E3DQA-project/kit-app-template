import math
import random
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from nycu.ellipse_calibration.model import (
    Frame,
    Orbit,
    Session,
    dot,
    fit_walk,
    load,
    payload,
    save,
    sub,
)


class OrbitTests(unittest.TestCase):
    def test_canonical_preserves_order(self):
        rng = random.Random(124)
        for _ in range(50):
            o = Orbit(
                a=rng.uniform(0.2, 6),
                b=rng.uniform(0.2, 6),
                heading=rng.uniform(-720, 720),
                phase=rng.uniform(-360, 360),
                direction=rng.choice([-1, 1]),
                count=17,
            )
            for i in range(o.count):
                for left, right in zip(o.pose(i), o.canonical().pose(i)):
                    for x, y in zip(left, right):
                        self.assertAlmostEqual(x, y)

    def test_world(self):
        for f in [Frame(), Frame((3, 4, 5), (0, 1, 0), (-1, 0, 0), (0, 0, 1))]:
            o = Orbit(cx=2, cy=3, height=7, a=4, b=2, count=4)
            for i, xy in enumerate([(6, 3), (2, 5), (-2, 3), (2, 1)]):
                pos, right, up, back = o.pose(i, f)
                self.assertEqual(up, f.n)
                self.assertAlmostEqual(dot(right, back), 0)
                self.assertAlmostEqual(
                    dot(back, sub(pos, f.world(2, 3, 7))), [4, 2][i % 2]
                )
                for x, y in zip(pos, f.world(*xy, 7)):
                    self.assertAlmostEqual(x, y)
            self.assertAlmostEqual(replace(o, direction=-1).xy(1)[1], 1)
            self.assertAlmostEqual(replace(o, heading=90).xy(0)[1], 7)

    def test_edit(self):
        s = Session()
        s.index = 120
        s.playing = True
        s.edit(a=9)
        self.assertEqual(s.index, 120)
        self.assertFalse(s.playing)
        for bad in [
            {"b": 0},
            {"a": float("nan")},
            {"fps": True},
            {"count": 0},
            {"width": 99999},
        ]:
            with self.assertRaises(ValueError):
                s.edit(**bad)
        self.assertEqual(s.orbit.a, 9)
        s.edit(count=20)
        self.assertEqual(s.index, 19)
        with self.assertRaises(ValueError):
            Frame(n=(0, -1, 0)).validate()

    def test_file(self):
        scene = {"uri": "here", "sha256": "123"}
        data = payload(Orbit(), scene)
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "test.json"
            save(p, data)
            self.assertEqual(payload(load(p, scene), scene), data)
            with self.assertRaises(FileExistsError):
                save(p, data)
            with self.assertRaises(ValueError):
                load(p, dict(scene, sha256="456"))
            with self.assertRaises(ValueError):
                load(p, dict(scene, uri="new"))
            self.assertEqual(load(p, dict(scene, uri="new"), True), Orbit())
            with self.assertRaises(ValueError):
                save(p, {"x": float("inf")}, True)
            self.assertEqual(load(p, scene), Orbit())
            save(p, dict(data, schema=2), True)
            with self.assertRaises(ValueError):
                load(p, scene)

    def test_ordered_pitch_and_near_circle(self):
        o = Orbit(a=3.0000001, b=3.0, heading=179.9, phase=80)
        self.assertEqual(o.canonical().heading, 179.9)
        for angle in (-180.01, -0.01, 180.01, 360.01):
            changed = replace(o, heading=angle)
            self.assertLess(math.dist(changed.xy(24), changed.canonical().xy(24)), 1e-9)

    def test_rotated_basis_and_camera_axes(self):
        q = math.sqrt(0.5)
        f = Frame((7, 4, 3), (q, q, 0), (-q, q, 0), (0, 0, 1))
        f.validate()
        o = Orbit(cx=-2, cy=5, height=1, heading=39, phase=-25)
        for i in range(o.count):
            p, right, up, back = o.pose(i, f)
            self.assertAlmostEqual(dot(sub(p, f.origin), up), 1)
            self.assertAlmostEqual(dot(back, right), 0)
            self.assertAlmostEqual(dot(right, up), 0)
            self.assertAlmostEqual(math.dist(f.plane(p), o.xy(i)), 0)
            self.assertGreater(dot(sub(p, f.world(-2, 5, 1)), back), 0)
        self.assertNotEqual(o.xy(0), o.xy(299))

    def test_load_rejects_corrupt_and_oversize(self):
        scene = {"uri": "here", "units": 1}
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "test.json"
            for data in (b"{}", b"NaN", b" " * 65537):
                p.write_bytes(data)
                with self.assertRaises(ValueError):
                    load(p, scene)
            save(p, payload(Orbit(), scene), True)
            with self.assertRaisesRegex(ValueError, "units"):
                load(p, dict(scene, units=0.01), True)


class WalkTrailTests(unittest.TestCase):
    def test_jump_is_not_a_walk(self):
        from nycu.ellipse_calibration.model import WalkTrail

        trail = WalkTrail()
        trail.jump((0, 0))
        trail.visit((0.001, 0), 0.01)
        self.assertFalse(trail.points)
        trail.visit((1, 0), 0.01)
        trail.jump((10, 0))
        trail.jump((20, 0))
        trail.visit((20, 1), 0.01)
        self.assertEqual(list(trail.strokes()), [[(0, 0), (1, 0)], [(20, 0), (20, 1)]])

    def test_bounded_and_projected(self):
        from nycu.ellipse_calibration.model import WalkTrail

        trail = WalkTrail(4)
        frame = Frame()
        for i in range(12):
            trail.visit(frame.plane((i, 2 * i, 3)), 0.01)
        self.assertEqual(list(trail.strokes()), [[(i, -3) for i in range(8, 12)]])


class WalkFitTests(unittest.TestCase):
    def test_rotated_ellipse_and_settings(self):
        target = Orbit(cx=2.5, cy=-7, a=6, b=2, heading=137, count=80)
        settings = Orbit(height=3, phase=47, direction=-1, fps=24, count=512)
        fitted = fit_walk([target.xy(i) for i in range(80)], settings)
        for key in ("cx", "cy", "heading"):
            self.assertAlmostEqual(getattr(fitted, key), getattr(target, key))
        self.assertAlmostEqual(fitted.a, 6 * 1.03)
        self.assertAlmostEqual(fitted.b, 2 * 1.03)
        self.assertEqual(
            replace(fitted, cx=0.0, cy=0.0, heading=0.0, a=4.0, b=3.0), settings
        )

    def test_bent_walk_contains_all_samples_and_ignores_revisits(self):
        path = [(i / 20, math.sin(i / 13) + 0.03 * i) for i in range(200)]
        fit = fit_walk(path, Orbit())
        self.assertEqual(fit, fit_walk(path + path[30:120] * 8, Orbit()))
        angle = math.radians(fit.heading)
        c, s = math.cos(angle), math.sin(angle)
        for x, y in path:
            u, v = x - fit.cx, y - fit.cy
            self.assertLessEqual(
                math.hypot((c * u + s * v) / fit.a, (c * v - s * u) / fit.b),
                1 / 1.03 + 1e-8,
            )

    def test_reject_degenerate(self):
        for path in (
            [],
            [(0, 0)] * 9,
            [(0, 0), (1, 1), (2, 2)],
            [(0, 0), (1, 1), (float("nan"), 2)],
        ):
            with self.assertRaises(ValueError):
                fit_walk(path, Orbit())

    def test_circle_retains_heading(self):
        self.assertEqual(
            fit_walk([(1, 0), (0, 1), (-1, 0), (0, -1)], Orbit(heading=78)).heading, 78
        )
