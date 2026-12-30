import json
import tempfile
import unittest
from pathlib import Path

from nycu.ellipse_calibration.model import Frame, Orbit, fit_walk
from nycu.ellipse_calibration.mos import read_tracks


class TestMos(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.asset = self.root / "scene" / "generated.usdz"
        self.scene = dict(
            uri=self.asset.as_uri(),
            units=0.01,
            root="/World",
            transform=[[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [3, 4, 5, 1]],
        )
        self.frame = Frame(v=(0, 0, 1), n=(0, -1, 0))

    def write(self, name, points, **changes):
        folder = self.root / name
        folder.mkdir()
        track = dict(
            schema="usd-camera-world-v1",
            up_axis="Y",
            meters_per_unit=0.01,
            samples=[dict(position_xyz=p) for p in points],
        )
        row = dict(
            phase="formal",
            mode="interactive",
            asset=str(self.asset),
            session_id=name,
            item=1,
            participant_code="private" + name,
            trajectory=track,
        )
        row.update(changes)
        (folder / "001.json").write_text(json.dumps(row))

    def read(self):
        return read_tracks(str(self.root), self.scene, self.frame)

    def test_filter_and_transform(self):
        pts = [(1, 9, 2), (2, 7, 3)]
        self.write("a", pts)
        self.write("b", pts, asset=str(self.root / "other" / self.asset.name))
        self.write("c", pts, phase="practice")
        self.write("d", pts, mode="video")
        self.write("e", pts, session_id="a")
        tracks, report = self.read()
        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0].line, ((4, 3), (5, 2)))
        self.assertNotIn("private", repr(tracks))
        self.assertIn("4 skipped", report)

    def test_invalid(self):
        self.write("a", [(0, float("nan"), 0)])
        self.write("b", [])
        self.write("c", [(1, 2)])
        self.write("d", [(1, 2, 3)])
        self.scene["units"] = 1
        (self.root / "bad.json").write_text("{")
        tracks, report = self.read()
        self.assertFalse(tracks)
        self.assertIn("5 invalid", report)

    def test_long_tracks_and_union(self):
        self.write("a", [(0, 0, 0), (30, 0, 0)] + [(0, 0, 1)] * 5000)
        self.write("b", [(0, 0, 0), (0, 0, 6), (-3, 0, 0)])
        self.write("c", [(4, 0, 1)], participant_code="privateb")
        tracks, _ = self.read()
        a, b, c = tracks
        self.assertLess(len(a.line), 2048)
        self.assertIn((33, 5), a.boundary)
        self.assertEqual(c.boundary, ((7, 4),))
        self.assertTrue(c.label.startswith("P02"))
        merged = fit_walk(a.boundary + b.boundary, Orbit())
        self.assertEqual(
            merged, fit_walk([(3, 5), (33, 5), (3, 4), (3, -1), (0, 5)], Orbit())
        )
        self.assertGreater(merged.a, fit_walk(b.boundary, Orbit()).a)
