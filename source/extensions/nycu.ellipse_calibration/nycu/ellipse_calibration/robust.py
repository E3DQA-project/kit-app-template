"""Trim a trajectory distribution, then enclose the retained points."""

import math
from collections import Counter

from .model import check
from .shapes import fit_shape


def _weighted_positions(tracks):
    # Split each participant's vote equally across their selected recordings.
    # Repeated identical positions (e.g. pauses) do not add votes.
    tracks = [(person, sorted(set(points))) for person, points in tracks]
    tracks = [(person, points) for person, points in tracks if points]
    counts = Counter(person for person, _ in tracks)
    weights = Counter()
    for person, points in tracks:
        weight = 1 / (len(counts) * counts[person] * len(points))
        for point in points:
            weights[point] += weight
    return weights


def _central(weights, distance, target):
    mass = 0
    result = []
    for p in sorted(weights, key=lambda p: (distance(p), p)):
        result.append(p)
        mass += weights[p]
        if mass >= target - 1e-12:
            break
    return result


def fit_robust(tracks, orbit, percent=95, mode="Ellipse"):
    """Approximate a trimmed covariance ellipse, then reuse the full-fit margin."""
    check(90 <= percent <= 99, "Choose 90 to 99 percent.")
    w = _weighted_positions(tracks)
    check(len(w) >= 20, "Robust fit needs at least 20 distinct positions.")
    check(
        all(math.isfinite(x) and math.isfinite(y) for x, y in w),
        "Invalid walk coordinates",
    )
    target = percent / 100
    cx, cy = (_central(w, lambda p: p[i], 0.5)[-1][i] for i in range(2))
    active = _central(w, lambda p: math.hypot(p[0] - cx, p[1] - cy), target)

    # Concentration steps: repeatedly keep the closest weighted fraction in
    # Mahalanobis distance. The common determinant factor cancels in sorting.
    for _ in range(16):
        mass = math.fsum(w[p] for p in active)
        cx, cy = (math.fsum(w[p] * p[i] for p in active) / mass for i in range(2))
        xx = xy = yy = 0.0
        for p in active:
            x, y = p[0] - cx, p[1] - cy
            xx += w[p] * x * x
            xy += w[p] * x * y
            yy += w[p] * y * y
        check(
            xx * yy - xy * xy > 1e-10 * (xx + yy) ** 2,
            "Too narrow after trimming. Try full fit.",
        )

        def distance(p):
            x, y = p[0] - cx, p[1] - cy
            return yy * x * x - 2 * xy * x * y + xx * y * y

        new = _central(w, distance, target)
        if set(new) == set(active):
            break
        active = new
    fitted = fit_shape(active, orbit, mode)
    angle = math.radians(fitted.heading)
    c, s = math.cos(angle), math.sin(angle)

    def inside(p):
        x, y = p[0] - fitted.cx, p[1] - fitted.cy
        return (
            abs((x * c + y * s) / fitted.a) ** fitted.n
            + abs((-x * s + y * c) / fitted.b) ** fitted.n
            <= 1
        )

    return fitted, math.fsum(weight for p, weight in w.items() if inside(p))
