"""Formal results never mix with practice or overwrite another item."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


store = load_module("pilot_ratings")
Trajectory = load_module("pilot_trajectory").Trajectory


class FormalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, PILOT_RATING_DIR=str(self.root / "training"))
        env.start()
        self.addCleanup(env.stop)
        self.params = dict(formal_root=self.root / "study", participant_code="TEST-01")
        self.scores = dict(E=2, F=3, C=4)
        self.track = dict(samples=[dict(t_ns=123, position_xyz=[0, 0, 5],
                                        orientation_xyzw=[0, 0, 0, 1], forward_xyz=[0, 0, -1])])

    def save(self, mode="interactive", **options):
        return store.save_rating("session", "en", 1, (mode, "/sample"), 0, self.scores, **options)

    def test_same_session_distinct_files(self):
        practice = self.save()
        study = self.save(**self.params, trajectory=self.track)
        self.assertNotEqual(study, practice)
        row = json.loads(study.read_text())
        self.assertEqual(row["trajectory"], self.track)
        self.assertEqual(row["participant_code"], "TEST-01")
        self.assertEqual(row["phase"], "formal")
        self.assertNotIn("participant_code", json.loads(practice.read_text()))
        self.assertNotIn("trajectory", json.loads(practice.read_text()))

    def test_wrong_phase_or_missing_path(self):
        with self.assertRaises(ValueError):
            self.save(**self.params)
        with self.assertRaises(ValueError):
            self.save(**self.params, trajectory={"samples": []})
        with self.assertRaises(ValueError):
            self.save("video", **self.params, trajectory=self.track)
        with self.assertRaises(ValueError):
            self.save(trajectory=self.track)
        self.params["formal_root"] = self.root / "training"
        with self.assertRaises(ValueError):
            self.save("video", **self.params)

    def test_video_unknown_and_no_track(self):
        self.scores["C"] = None
        row = json.loads(self.save("video", **self.params).read_text())
        self.assertEqual(row["unable_to_judge"], ["C"])
        self.assertNotIn("trajectory", row)

    def test_failed_publish_retry_and_conflict(self):
        with patch.object(store.os, "link", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.save(**self.params, trajectory=self.track)
        self.assertFalse(list(self.root.rglob("*.json")))
        path = self.save(**self.params, trajectory=self.track)
        original = path.read_bytes()
        self.assertEqual(self.save(**self.params, trajectory=self.track), path)
        self.scores["E"] = 5
        with self.assertRaises(FileExistsError):
            self.save(**self.params, trajectory=self.track)
        self.assertEqual(path.read_bytes(), original)

    def test_camera_switch_rejected(self):
        track = Trajectory("/PilotCamera", "Y", .01)
        with self.assertRaises(ValueError):
            track.capture(type("Viewport", (), {"camera_path": "/OtherCamera"})())
        self.assertEqual(track.samples, [])
