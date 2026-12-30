"""Record the active viewport, in USD stage world coordinates, during exploration."""
import math
import time
from datetime import datetime, timezone


class Trajectory:
    def __init__(self, camera_path, up_axis, meters_per_unit):
        self.start = time.perf_counter_ns()
        self.samples = []
        self.data = {
            "schema": "usd-camera-world-v1",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "camera_path": str(camera_path),
            "up_axis": str(up_axis),
            "meters_per_unit": float(meters_per_unit),
            "camera_axes": "local -Z forward, +Y up",
            "sampling": "Kit update, monotonic elapsed time",
            "samples": self.samples,
        }

    def capture(self, viewport):
        elapsed = time.perf_counter_ns() - self.start
        if str(viewport.camera_path) != self.data["camera_path"]:
            raise ValueError("Active camera changed during exploration")
        # Gf matrices use row vectors. Invert the live view, not a stale USD default pose.
        pose = viewport.view.GetInverse()
        position = list(pose.ExtractTranslation())
        q = pose.ExtractRotation().GetQuat().GetNormalized()
        rotation = [*q.GetImaginary(), q.GetReal()]
        forward = [-pose[2][i] for i in range(3)]
        if not all(map(math.isfinite, position + rotation + forward)):
            raise ValueError("Non-finite camera pose")
        if self.samples:
            last = self.samples[-1]["orientation_xyzw"]
            if sum(a * b for a, b in zip(last, rotation)) < 0:
                rotation = [-v for v in rotation]
        self.samples.append(dict(t_ns=elapsed, position_xyz=position,
                                 orientation_xyzw=rotation, forward_xyz=forward))
