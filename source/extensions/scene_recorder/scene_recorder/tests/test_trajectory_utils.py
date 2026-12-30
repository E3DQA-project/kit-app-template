import pathlib
import shutil
import struct
import sys
import tempfile
import types
import unittest
import zlib


EXTENSION_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(EXTENSION_ROOT))

package = types.ModuleType("scene_recorder")
package.__path__ = [str(EXTENSION_ROOT / "scene_recorder")]
sys.modules["scene_recorder"] = package

from scene_recorder import trajectory_utils


def _write_one_pixel_rgb_png(path: pathlib.Path) -> None:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
        + chunk(b"IEND", b"")
    )


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
class AssembleVideoTests(unittest.TestCase):
    def test_assembles_odd_dimension_png_frames_as_h264_video(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            frames_dir = pathlib.Path(temp_dir) / "frames"
            frames_dir.mkdir()
            frame_path = frames_dir / "frame_000000.png"
            _write_one_pixel_rgb_png(frame_path)
            output_path = pathlib.Path(temp_dir) / "recording.mp4"

            assembled = trajectory_utils.assemble_video_from_frames(
                str(frames_dir), 15.0, str(output_path)
            )

            self.assertTrue(assembled)
            self.assertTrue(output_path.is_file())
            self.assertGreater(output_path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
