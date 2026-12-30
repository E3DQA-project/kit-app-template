import pathlib
import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock


EXTENSION_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(EXTENSION_ROOT))

# The package __init__ starts the Kit UI extension, which is unavailable in
# this standalone unit-test process.  Register only its package path so the
# recorder and its pure-Python helpers can be imported normally.
package = types.ModuleType("scene_recorder")
package.__path__ = [str(EXTENSION_ROOT / "scene_recorder")]
sys.modules["scene_recorder"] = package

from scene_recorder.camera_recorder import CameraRecorder


class CameraRecorderTests(unittest.TestCase):
    def test_defaults_to_fifteen_fps_and_a_three_hundred_frame_hard_cap(self):
        recorder = CameraRecorder()

        self.assertEqual(recorder.sample_fps, 15.0)
        self.assertEqual(recorder.max_frames, 300)

    def test_stops_after_recording_the_hard_cap_frame(self):
        recorder = CameraRecorder(sample_fps=15.0, max_frames=2)
        recorder._subscribe_update = lambda: None

        with mock.patch(
            "scene_recorder.camera_recorder._read_camera_pose",
            return_value={"position": [0.0, 0.0, 0.0]},
        ):
            recorder.start()
            recorder._on_update(SimpleNamespace(payload={"dt": 1.0}))
            recorder._on_update(SimpleNamespace(payload={"dt": 1.0}))

        self.assertEqual(recorder.frame_count, 2)
        self.assertFalse(recorder.is_recording)
        self.assertEqual(recorder.stop_reason, "frame_hard_cap")

        trajectory, frame_paths = recorder.stop()

        self.assertEqual(len(trajectory), 2)
        self.assertEqual(frame_paths, [])

    def test_unlimited_recorder_continues_past_the_same_frame_count(self):
        recorder = CameraRecorder(sample_fps=15.0, max_frames=None)
        recorder._subscribe_update = lambda: None

        with mock.patch(
            "scene_recorder.camera_recorder._read_camera_pose",
            return_value={"position": [0.0, 0.0, 0.0]},
        ):
            recorder.start()
            recorder._on_update(SimpleNamespace(payload={"dt": 1.0}))
            recorder._on_update(SimpleNamespace(payload={"dt": 1.0}))
            recorder._on_update(SimpleNamespace(payload={"dt": 1.0}))

        self.assertEqual(recorder.frame_count, 3)
        self.assertTrue(recorder.is_recording)


if __name__ == "__main__":
    unittest.main()
