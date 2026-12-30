"""Read formal Pilot records without retaining ratings or participant codes."""

import json
import math
from dataclasses import dataclass
from pathlib import Path

from .model import _hull, check


@dataclass(frozen=True)
class Track:
    label: str
    line: tuple
    boundary: tuple
    count: int
    person: int
    positions: tuple


def project(position, transform, frame):
    check(
        isinstance(position, list)
        and len(position) == 3
        and all(type(x) in (int, float) and math.isfinite(x) for x in position),
        "Invalid position",
    )
    # pilot_practice.open_scene replaces /World with diag(1,-1,-1,1).
    # Undo it before applying the live Viewer /World (USD row vectors).
    x, y, z = position
    world = tuple(x * a - y * b - z * c + d for a, b, c, d in zip(*transform))[:3]
    xy = frame.plane(world)
    check(all(math.isfinite(v) for v in xy), "Invalid projection")
    return xy


def read_tracks(folder, scene, frame):
    root = Path(folder).expanduser()
    check(folder.strip() and root.is_dir(), "Enter a Pilot formal results folder.")
    check(scene["root"] == "/World", "Expected a Matrix /World scene.")
    tracks, people, seen = [], {}, set()
    skipped = invalid = 0
    for path in sorted(root.rglob("*.json")):
        try:
            with path.open(encoding="utf8") as stream:
                row = json.load(stream)
            if (
                not isinstance(row, dict)
                or row.get("phase") != "formal"
                or row.get("mode") != "interactive"
                or Path(row["asset"]).resolve().as_uri() != scene["uri"]
            ):
                skipped += 1
                continue
            key = (row["session_id"], row["item"])
            if key in seen:
                skipped += 1
                continue
            data = row["trajectory"]
            check(
                data["schema"] == "usd-camera-world-v1"
                and data["up_axis"] == "Y"
                and math.isclose(data["meters_per_unit"], scene["units"]),
                "Incompatible Pilot coordinates",
            )
            code = row["participant_code"].strip()
            check(code and data["samples"], "Missing participant or samples")
            points = [
                project(s["position_xyz"], scene["transform"], frame)
                for s in data["samples"]
            ]
            # The convex hull of the union equals the hull of the individual hulls.
            # Keep every extreme point for fitting, even for long recordings.
            boundary = tuple(_hull(points)) or (points[0],)
            stride = max(1, math.ceil((len(points) - 1) / 1500))
            line = tuple(points[:-1:stride]) + (points[-1],)
            person = people.setdefault(code, len(people) + 1)
            tracks.append(
                Track(
                    f"P{person:02d}  /  Track {len(tracks) + 1:02d}",
                    line,
                    boundary,
                    len(points),
                    person,
                    tuple(set(points)),
                )
            )
            seen.add(key)
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
            RuntimeError,
        ):
            invalid += 1
    return (
        tracks,
        f"{len(tracks)} matched   ·   {skipped} skipped   ·   {invalid} invalid",
    )
