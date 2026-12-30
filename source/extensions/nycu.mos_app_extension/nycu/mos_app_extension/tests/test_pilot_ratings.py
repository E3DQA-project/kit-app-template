"""Exercise the rehearsal store without importing the Kit extension."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "_practice_store", root / "pilot_ratings.py", submodule_search_locations=[str(root)])
store = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = store
spec.loader.exec_module(store)


class RatingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        env = patch.dict(os.environ, PILOT_RATING_DIR=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.scores = dict(E=1, F=3, C=5)

    def save(self, session="a", index=1):
        return store.save_rating(session, "zh-TW", index, ("video", "/clip.mp4"), 1, self.scores)

    def test_anchors_and_video_only_option(self):
        for language, labels, unknown in (
            ("zh-TW", ["非常差", "差", "普通", "好", "非常好"], "無法判定"),
            ("en", ["Bad", "Poor", "Fair", "Good", "Excellent"], "Unable to judge"),
        ):
            expected = [(i, f"{i}  {label}") for i, label in enumerate(labels, 1)]
            self.assertEqual(list(store.rating_labels(language, False).items()), expected)
            self.assertEqual(list(store.rating_labels(language, True).items()), expected + [(None, unknown)])

    def test_record(self):
        path = self.save()
        row = json.loads(path.read_text())
        self.assertEqual(row["phase"], "practice")
        self.assertEqual(row["questionnaire"], "efc-v3-rehearsal-4")
        self.assertEqual(row["scores"], self.scores)
        self.assertEqual(row["replays"], 1)
        self.assertNotIn("name", row)
        self.assertNotEqual(self.save("b"), path)
        self.assertNotEqual(self.save(index=2), path)

    def test_reject_partial_or_invalid(self):
        for bad in (True, 0, 2.5, 5.5, 1.2, float("nan"), "3"):
            self.scores["C"] = bad
            with self.assertRaises(ValueError):
                self.save()
        del self.scores["C"]
        with self.assertRaises(ValueError):
            self.save()
        self.assertFalse(list(self.folder.iterdir()))

    def test_unable_is_explicit_and_video_only(self):
        self.assertEqual(store.OPTIONS, (1, 2, 3, 4, 5))
        for key in "EFC":
            self.scores[key] = None
            record = json.loads(self.save().read_text())
            self.assertIsNone(record["scores"][key])
            self.assertIn(key, record["unable_to_judge"])
            with self.assertRaises(ValueError):
                store.save_rating("b", "en", 1, ("interactive", "/a.usdz"), 0, self.scores)
        self.assertEqual(record["unable_to_judge"], list("EFC"))

    def test_failed_save_then_retry(self):
        with patch.object(store.os, "replace", side_effect=OSError("no space")):
            with self.assertRaises(OSError):
                self.save()
        self.assertFalse(list(self.folder.rglob("*.json")))
        self.assertTrue(self.save().is_file())
