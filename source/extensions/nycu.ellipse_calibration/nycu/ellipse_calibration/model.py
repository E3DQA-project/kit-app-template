"""World-space exploration envelope and its single, deterministic preview rule."""

import json
import math
import os
import tempfile
from collections import deque
from dataclasses import asdict, dataclass, replace


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def cross(a, b):
    x, y, z = a
    i, j, k = b
    return y * k - z * j, z * i - x * k, x * j - y * i


def unit(a):
    length = math.hypot(*a)
    return tuple(x / length for x in a)


def check(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class Frame:
    origin: tuple = (0, 0, 0)
    u: tuple = (1, 0, 0)
    v: tuple = (0, 0, -1)
    n: tuple = (0, 1, 0)

    def validate(self):
        for vec in (self.origin, self.u, self.v, self.n):
            check(len(vec) == 3 and all(map(math.isfinite, vec)), "Invalid frame")
        for axis in (self.u, self.v, self.n):
            check(abs(dot(axis, axis) - 1) < 1e-7, "Non-unit axis")
        check(
            abs(dot(self.u, self.v)) < 1e-7
            and math.dist(cross(self.u, self.v), self.n) < 1e-7,
            "Invalid basis",
        )

    def world(self, x, y, h):
        return tuple(
            o + x * i + y * j + h * k
            for o, i, j, k in zip(self.origin, self.u, self.v, self.n)
        )

    def plane(self, p):
        d = sub(p, self.origin)
        return dot(d, self.u), dot(d, self.v)


@dataclass(frozen=True)
class Orbit:
    cx: float = 0.0
    cy: float = 0.0
    a: float = 4.0
    b: float = 3.0
    heading: float = 0.0
    height: float = 0.0
    phase: float = 0.0
    direction: int = 1
    fps: int = 15
    count: int = 300
    fov: float = 90.0
    width: int = 960
    height_px: int = 540
    near: float = 0.001
    far: float = 10000.0
    n: float = 2.0

    @property
    def area(self):
        return (
            4
            * self.a
            * self.b
            * math.gamma(1 + 1 / self.n) ** 2
            / math.gamma(1 + 2 / self.n)
        )

    def canonical(self):
        for key, val in asdict(self).items():
            check(
                type(val) in (int, float) and math.isfinite(val) and abs(val) <= 1e8,
                "Invalid " + key,
            )
        for key in ("direction", "fps", "count", "width", "height_px"):
            check(type(getattr(self, key)) is int, "Expected integer " + key)
        check(
            self.direction in (-1, 1)
            and 1 <= self.fps <= 120
            and 2 <= self.count <= 3600,
            "Invalid timing or direction",
        )
        check(
            64 <= self.width <= 3840
            and 64 <= self.height_px <= 2160
            and not (self.width % 2 or self.height_px % 2),
            "Use even sizes 64..3840 x 64..2160",
        )
        check(0 < self.near < self.far and 1 <= self.fov <= 175, "Invalid optics")
        check(min(self.a, self.b) >= 1e-6, "Semi-axes must be positive")
        check(1 <= self.n <= 8, "Use n from 1 to 8")
        swap = self.a < self.b
        angle = self.heading + (90 if swap else 0)
        heading = angle % 180
        return replace(
            self,
            a=max(self.a, self.b),
            b=min(self.a, self.b),
            heading=heading,
            phase=(self.phase - (90 if swap else 0) + (angle - heading)) % 360,
        )

    def xy(self, index):
        t = math.radians(self.phase + self.direction * 360 * index / self.count)
        r = math.radians(self.heading)
        u, v = math.cos(t), math.sin(t)
        # Radial intersection in normalized coordinates keeps axis crossings smooth.
        scale = (
            1 if self.n == 2 else (abs(u) ** self.n + abs(v) ** self.n) ** (-1 / self.n)
        )
        x, y = self.a * u * scale, self.b * v * scale
        return self.cx + x * math.cos(r) - y * math.sin(r), self.cy + x * math.sin(
            r
        ) + y * math.cos(r)

    def pose(self, index, frame=Frame()):
        pos = frame.world(*self.xy(index), self.height)
        back = unit(sub(pos, frame.world(self.cx, self.cy, self.height)))
        return pos, unit(cross(frame.n, back)), frame.n, back


class Session:
    def __init__(self):
        self.orbit = Orbit()
        self.index = 0
        self.playing = False

    def edit(self, **values):
        self.orbit = replace(self.orbit, **values).canonical()
        self.playing = False
        self.index = min(self.index, self.orbit.count - 1)


def payload(orbit, scene):
    settings = asdict(orbit.canonical())
    if settings["n"] == 2:
        del settings["n"]
    return {
        "schema": 2 if "n" in settings else 1,
        "sampler": "superellipse_orbit_v2" if "n" in settings else "ellipse_orbit_v1",
        "gaze": "inward_gaze_v1",
        "adapter": "usd_v1",
        "sampling": "phase + direction * 360 * i / count",
        "fit": "horizontal",
        "scene": scene,
        "orbit": settings,
    }


def load(path, scene, rebind=False):
    with path.open("rb") as f:
        raw = f.read(65537)
    check(len(raw) <= 65536, "File exceeds 64 KiB")
    data = json.loads(raw)
    check(
        isinstance(data, dict) and isinstance(data.get("scene"), dict), "Invalid scene"
    )
    expected = dict(scene)
    if rebind:
        expected["uri"] = data["scene"].get("uri")
    for key, value in expected.items():
        check(data["scene"].get(key) == value, "Scene mismatch: " + key)
    orbit = Orbit(**data["orbit"]).canonical()
    check(data == payload(orbit, expected), "Invalid version or noncanonical settings")
    return orbit


def save(path, data, overwrite=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, allow_nan=False, sort_keys=True, indent=2)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as f:
        temp = f.name
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if overwrite:
                os.replace(temp, path)
            else:
                os.link(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)


class WalkTrail:
    """Bounded horizontal samples. A jump seeds the next stroke without joining it."""

    def __init__(self, limit=2048):
        self.points = deque(maxlen=limit)
        self.last = None
        self.new_stroke = True

    def jump(self, xy):
        self.last = xy
        self.new_stroke = True

    def visit(self, xy, spacing):
        if self.last is None:
            self.jump(xy)
        if math.dist(self.last, xy) < spacing:
            return
        if self.new_stroke:
            self.points.append((True, self.last))
            self.new_stroke = False
        self.points.append((False, xy))
        self.last = xy

    def strokes(self):
        line = []
        for start, xy in self.points:
            if start:
                if len(line) > 1:
                    yield line
                line = []
            line.append(xy)
        if len(line) > 1:
            yield line


def _hull(points):
    """Ignore sampling density and repeated visits to the interior."""

    def chain(ordered):
        result = []
        for p in ordered:
            while len(result) >= 2:
                x, y = sub(result[-1], result[-2])
                u, v = sub(p, result[-2])
                if x * v - y * u > 0:
                    break
                result.pop()
            result.append(p)
        return result[:-1]

    points = sorted(set(points))
    return chain(points) + chain(reversed(points))


def fit_walk(points, orbit):
    """Approximate the minimum-area enclosing ellipse, then ensure coverage."""
    points = list(points)
    check(
        all(math.isfinite(x) and math.isfinite(y) for x, y in points),
        "Invalid walk coordinates",
    )
    hull = _hull(points)
    check(len(hull) >= 3, "Walk farther and turn a corner before fitting.")
    n = len(hull)
    cx = math.fsum(x for x, _ in hull) / n
    cy = math.fsum(y for _, y in hull) / n
    xx = math.fsum((x - cx) ** 2 for x, _ in hull) / n
    yy = math.fsum((y - cy) ** 2 for _, y in hull) / n
    xy = math.fsum((x - cx) * (y - cy) for x, y in hull) / n

    # Khachiyan update in two dimensions. Update the weighted covariance
    # directly, avoiding a matrix dependency in the standalone tests.
    for _ in range(256):
        det = xx * yy - xy * xy
        check(det > 1e-10 * (xx + yy) ** 2, "Walk a wider turn before fitting.")
        farthest = 0.0
        for x, y in hull:
            u, v = x - cx, y - cy
            distance = (yy * u * u - 2 * xy * u * v + xx * v * v) / det
            if distance > farthest:
                farthest, dx, dy = distance, u, v
        if farthest <= 2.01:
            break
        step = (farthest - 2) / (3 * farthest)
        cx += step * dx
        cy += step * dy
        xx = (1 - step) * (xx + step * dx * dx)
        yy = (1 - step) * (yy + step * dy * dy)
        xy = (1 - step) * (xy + step * dx * dy)

    delta = math.hypot(xx - yy, 2 * xy)
    major, minor = xx + yy + delta, xx + yy - delta
    check(minor > 0.0001 * major, "Walk a wider turn before fitting.")
    a, b = math.sqrt(major), math.sqrt(minor)
    heading = math.degrees(math.atan2(2 * xy, xx - yy)) / 2 % 180
    if b > 0.99 * a:
        heading = orbit.heading
        b = a
    angle = math.radians(heading)
    c, s = math.cos(angle), math.sin(angle)
    # A finite iteration budget can leave extreme points just outside.
    scale = 1.03 * max(
        math.hypot((c * (x - cx) + s * (y - cy)) / a, (c * (y - cy) - s * (x - cx)) / b)
        for x, y in hull
    )
    return replace(
        orbit, n=2.0, cx=cx, cy=cy, a=a * scale, b=b * scale, heading=heading
    ).canonical()
