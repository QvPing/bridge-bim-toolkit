"""Millimetre centerline validation and rod clearance screening."""

import copy
import itertools
import math

import numpy as np


def _point(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(label + ": expected [x,y,z] in millimetres")
    result = [float(x) for x in value]
    if not all(math.isfinite(x) for x in result):
        raise ValueError(label + ": coordinates must be finite")
    return result


def _distance(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _arc_radius(curve):
    a, b, c = (curve[k] for k in ("start_mm", "mid_mm", "end_mm"))
    u, v = ([b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)])
    cross = (
        u[1] * v[2] - u[2] * v[1],
        u[2] * v[0] - u[0] * v[2],
        u[0] * v[1] - u[1] * v[0],
    )
    area2 = math.sqrt(sum(x * x for x in cross))
    if area2 <= 1e-8:
        raise ValueError("Arc points are collinear or coincident")
    return _distance(a, b) * _distance(b, c) * _distance(c, a) / (2 * area2)


def normalize_input(data):
    """Pure input validation shared by offline preflight and Revit execution."""
    if not isinstance(data, dict) or not isinstance(data.get("bars"), list):
        raise TypeError("Input must be an object containing bars[]")
    if not data["bars"]:
        raise ValueError("Empty bars[] cannot be imported")
    if data.get("units") not in ("mm", "millimetres", "millimeters"):
        raise ValueError("Only millimetre input is supported")
    seen, result = set(), []
    for source in data["bars"]:
        b = copy.deepcopy(source)
        uid = b.get("uid")
        if not isinstance(uid, str) or not uid.strip():
            raise ValueError("Expected non-empty uid: " + str(uid))
        if uid in seen:
            raise ValueError("Duplicate input uid: " + uid)
        seen.add(uid)
        diameter = float(b.get("diameter_mm", b.get("diameter", 0)))
        if not math.isfinite(diameter) or diameter <= 0:
            raise ValueError(uid + ": unsupported diameter " + str(diameter))
        b["diameter_mm"] = diameter
        if b.get("hold_reason"):
            raise ValueError(
                uid
                + ": held input cannot be silently omitted: "
                + str(b["hold_reason"])
            )
        raw_curves = b.get("curves")
        if not raw_curves:
            points = [_point(p, uid) for p in b.get("points_mm", [])]
            if len(points) < 2:
                raise ValueError(uid + ": requires curves[] or at least two points_mm")
            raw_curves = [
                {"type": "line", "start_mm": a, "end_mm": z}
                for a, z in itertools.pairwise(points)
            ]
        curves, inner_diameters = [], []
        for raw in raw_curves:
            kind = str(raw.get("type", "")).lower()
            if kind not in ("line", "arc"):
                raise ValueError(uid + ": unsupported curve type " + kind)
            curve = {"type": kind}
            for key in (
                ("start_mm", "end_mm", "mid_mm")
                if kind == "arc"
                else ("start_mm", "end_mm")
            ):
                curve[key] = _point(raw.get(key), uid + "/" + key)
            if _distance(curve["start_mm"], curve["end_mm"]) <= 1e-6:
                raise ValueError(uid + ": curve has coincident endpoints")
            if curves and _distance(curves[-1]["end_mm"], curve["start_mm"]) > 0.01:
                raise ValueError(uid + ": curves are not a continuous ordered chain")
            if kind == "arc":
                inner = 2 * _arc_radius(curve) - diameter
                if inner <= 0:
                    raise ValueError(
                        uid + ": bend radius is smaller than the bar radius"
                    )
                inner_diameters.append(inner)
            curves.append(curve)
        b["curves"] = curves

        b["min_inner_diameter_mm"] = min(inner_diameters, default=None)
        result.append(b)
    if data.get("bar_count", len(result)) != len(result):
        raise ValueError("Declared bar_count differs from input")
    return result


def arc_points(c, chord_mm):
    p, m, q = [np.asarray(c[k], float) for k in ("start_mm", "mid_mm", "end_mm")]
    u = m - p
    v = q - p
    n = np.cross(u, v)
    n2 = n @ n
    center = p + ((u @ u) * np.cross(v, n) + (v @ v) * np.cross(n, u)) / (2 * n2)
    x = p - center
    rad = np.linalg.norm(x)
    x /= rad
    y = np.cross(n / np.sqrt(n2), x)
    angle = math.atan2((q - center) @ y, (q - center) @ x) % (2 * math.pi)
    step_angle = 4 * math.asin(math.sqrt(min(1, chord_mm / (2 * rad))))
    if step_angle <= 0 or angle / step_angle > 100000:
        raise ValueError("Arc subdivision exceeds limit")
    steps = max(2, math.ceil(angle / step_angle))
    a = np.linspace(0, angle, steps + 1)
    return center + rad * (np.cos(a)[:, None] * x + np.sin(a)[:, None] * y)


def dot(x, y):
    return np.einsum("ij,ij->i", x, y)


def segment_dist2(a, b, p, q):
    v = b - a
    w = q - p
    a2 = v @ v
    b2 = dot(w, w)
    pq = p - a

    def point_to_rod(x):
        delta = x - a
        return dot(
            delta - np.clip((delta @ v) / a2, 0, 1)[:, None] * v,
            delta - np.clip((delta @ v) / a2, 0, 1)[:, None] * v,
        )

    def point_to_bars(x):
        delta = x - p
        res = delta - (np.clip(dot(delta, w) / b2, 0, 1)[:, None] * w)
        return dot(res, res)

    best = np.minimum.reduce(
        [point_to_rod(p), point_to_rod(q), point_to_bars(a), point_to_bars(b)]
    )
    vw = w @ v
    pv = pq @ v
    pw = dot(pq, w)
    den = a2 * b2 - vw * vw
    nonparallel = den > a2 * b2 * 1e-12
    s = (pv * b2 - vw * pw) / np.where(nonparallel, den, 1)
    t = (s * vw - pw) / b2
    ok = nonparallel & (s >= 0) & (s <= 1) & (t >= 0) & (t <= 1)
    delta = (a + s[:, None] * v) - (p + t[:, None] * w)
    return np.where(ok, np.minimum(best, dot(delta, delta)), best)


def screen(data, clearance_mm=0.0, chord_mm=0.1):
    """Return conservative candidates. End caps are modelled as hemispheres."""
    if not math.isfinite(chord_mm) or chord_mm <= 0:
        raise ValueError("Expected positive chord tolerance")
    if not math.isfinite(clearance_mm) or clearance_mm < 0:
        raise ValueError("Expected nonnegative clearance")
    bars = normalize_input(data)
    start, end, owner, radii, errors = [], [], [], [], []
    for bar in bars:
        for c in bar["curves"]:
            arc = c["type"] == "arc"
            points = arc_points(c, chord_mm) if arc else [c["start_mm"], c["end_mm"]]
            for p, q in itertools.pairwise(points):
                start.append(p)
                end.append(q)
                owner.append(bar["uid"])
                radii.append(bar["diameter_mm"] / 2)
                errors.append(chord_mm if arc else 0)
    p, q = np.asarray(start, float), np.asarray(end, float)
    rad = np.asarray(radii)
    error = np.asarray(errors)
    padding = (rad + error)[:, None]
    low = np.minimum(p, q) - padding
    high = np.maximum(p, q) + padding
    pairs = []
    seen = set()
    for rod in data["rods"]:
        uid = rod["uid"]
        if not isinstance(uid, str) or not uid.strip() or uid in seen:
            raise ValueError("Invalid or duplicate rod uid")
        seen.add(uid)
        a, b = [np.array(_point(rod[k], uid)) for k in ("a", "b")]
        r = float(rod["r"])
        if not math.isfinite(r) or r <= 0 or _distance(a, b) <= 1e-6:
            raise ValueError("Invalid rod: " + uid)
        lo = np.minimum(a, b) - r - clearance_mm
        hi = np.maximum(a, b) + r + clearance_mm
        ids = np.flatnonzero(np.all((high >= lo) & (low <= hi), axis=1))
        if not len(ids):
            continue
        gaps = (
            np.sqrt(np.maximum(0, segment_dist2(a, b, p[ids], q[ids]))) - rad[ids] - r
        )
        best = {}
        for i, gap in zip(ids, gaps):
            bound = float(gap - error[i])
            if bound <= clearance_mm:
                key = owner[i]
                best[key] = min(best.get(key, math.inf), bound)
        for bar_id, value in sorted(best.items()):
            pairs.append({"rod": uid, "bar": bar_id, "lower_bound_mm": value})
    return {
        "bars": len(bars),
        "rods": len(seen),
        "clearance_mm": clearance_mm,
        "chord_mm": chord_mm,
        "candidates": pairs,
    }


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--clearance", type=float, default=0.0)
    parser.add_argument("--chord", type=float, default=0.1)
    args = parser.parse_args()
    model = json.loads(args.input.read_text(encoding="utf-8-sig"))
    print(
        json.dumps(screen(model, args.clearance, args.chord), indent=2, allow_nan=False)
    )
