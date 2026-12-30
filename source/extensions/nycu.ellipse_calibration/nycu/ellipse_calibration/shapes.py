"""Approximate minimum-area enclosing convex superellipses in the walk plane."""

import math
from dataclasses import replace

from .model import _hull, check, fit_walk

MODES = ("Ellipse", "Superellipse", "Auto")
AUTO_N = (1.0, 1.25, 1.5, 1.75, 1.8, 1.9, 2.25, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0)


def _seeds(hull, ellipse):
    yield (
        ellipse.cx,
        ellipse.cy,
        math.radians(ellipse.heading),
        0.5 * math.log(ellipse.a / ellipse.b),
    )
    for deg in range(0, 90, 5):
        angle = math.radians(deg)
        c, s = math.cos(angle), math.sin(angle)
        u, v = zip(*((x * c + y * s, y * c - x * s) for x, y in hull))
        x, y = (max(u) + min(u)) / 2, (max(v) + min(v)) / 2
        yield (
            x * c - y * s,
            x * s + y * c,
            angle,
            0.5 * math.log((max(u) - min(u)) / (max(v) - min(v))),
        )


def _enclose(hull, ellipse, seeds, n):
    # Axes r*k and r/k have fixed product r². For each trial the farthest
    # hull vertex determines r, so every trial covers the entire convex hull.
    def radius(params):
        cx, cy, angle, log_k = params
        c, s = math.cos(angle), math.sin(angle)
        k = math.exp(log_k)
        return max(
            (
                abs(((x - cx) * c + (y - cy) * s) / k) ** n
                + abs(((y - cy) * c - (x - cx) * s) * k) ** n
            )
            for x, y in hull
        ) ** (1 / n)

    best = min(seeds, key=radius)
    r = radius(best)
    steps = [ellipse.a * 0.06, ellipse.a * 0.06, math.radians(3), 0.06]
    # Bounded coordinate search. Keep the best feasible solution at every step.
    for _ in range(36):
        changed = False
        for i, step in enumerate(steps):
            for delta in (step, -step):
                trial = list(best)
                trial[i] += delta
                score = radius(trial)
                if score < r:
                    best, r = trial, score
                    changed = True
                    break
        if not changed:
            steps = [step / 2 for step in steps]
            if steps[-1] < 1e-5:
                break
    cx, cy, angle, log_k = best
    k = math.exp(log_k)
    a, b = r * k * 1.03, r / k * 1.03
    if b > a:
        a, b, angle = b, a, angle + math.pi / 2
    return replace(
        ellipse, cx=cx, cy=cy, a=a, b=b, heading=math.degrees(angle) % 180, n=n
    ).canonical()


def fit_shape(points, orbit, mode="Ellipse"):
    check(mode in MODES, "Unknown shape mode")
    points = list(points)
    ellipse = fit_walk(points, orbit)
    if mode == "Ellipse" or (mode == "Superellipse" and orbit.n == 2):
        return ellipse
    hull = _hull(points)
    seeds = list(_seeds(hull, ellipse))
    if mode == "Superellipse":
        return _enclose(hull, ellipse, seeds, orbit.canonical().n)
    candidates = [ellipse] + [_enclose(hull, ellipse, seeds, n) for n in AUTO_N]
    return min(candidates, key=lambda o: o.area)
