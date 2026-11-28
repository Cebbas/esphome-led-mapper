"""Pure mapping maths: combine camera views, generate WLED/ESPHome output.

No Home Assistant imports here, so it can be tested on its own. A "mapping"
is the raw per-view format used throughout this project:

    {"led_count": N, "frame_width": W, "frame_height": H,
     "points": [{"index": i, "x": px|None, "y": px|None, "found": bool}, ...]}
"""
from __future__ import annotations

import json
import math
import statistics
from typing import Any


def _found(mapping: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {p["index"]: p for p in mapping["points"] if p.get("found")}


def _vertical_offsets(views: list[dict[str, Any]]) -> list[float]:
    """Per-view y offset so views agree on the height of shared LEDs. Each
    view is aligned against the already-aligned view sharing most LEDs."""
    adjusted = [{i: p["y"] for i, p in _found(views[0]["mapping"]).items()}]
    offsets = [0.0]
    for view in views[1:]:
        pts = _found(view["mapping"])
        best: list[float] = []
        for ref in adjusted:
            diffs = [ref[i] - pts[i]["y"] for i in ref if i in pts]
            if len(diffs) > len(best):
                best = diffs
        offset = statistics.median(best) if len(best) >= 3 else 0.0
        offsets.append(offset)
        adjusted.append({i: p["y"] + offset for i, p in pts.items()})
    return offsets


def _solve_xz(obs: list[tuple[float, float]]) -> tuple[float, float] | None:
    """Least squares for X, Z in u = X*cos(a) - Z*sin(a)."""
    m00 = m01 = m11 = b0 = b1 = 0.0
    for a, u in obs:
        c, s = math.cos(a), -math.sin(a)
        m00 += c * c
        m01 += c * s
        m11 += s * s
        b0 += c * u
        b1 += s * u
    det = m00 * m11 - m01 * m01
    if det < 1e-6:
        return None
    return (m11 * b0 - m01 * b1) / det, (m00 * b1 - m01 * b0) / det


def single_view_points(mapping: dict[str, Any]) -> list[dict[str, Any]]:
    """Treat one view as a flat (z = 0) layout so the preview still works."""
    cx = mapping["frame_width"] / 2.0
    fh = mapping["frame_height"]
    by_index = _found(mapping)
    out = []
    for i in range(mapping["led_count"]):
        p = by_index.get(i)
        if p is None:
            out.append({"index": i, "found": False, "x": None, "y": None,
                        "z": None, "views": [], "exact": False})
        else:
            out.append({"index": i, "found": True, "x": round(p["x"] - cx, 1),
                        "y": round(fh - p["y"], 1), "z": 0.0, "views": [0.0],
                        "exact": True})
    return out


def combine_views(
    views: list[dict[str, Any]], auto_center: bool = False
) -> list[dict[str, Any]]:
    """views: [{"angle": degrees, "mapping": raw mapping}], at least two,
    ordered so neighbours in the list share LEDs. Returns per-LED x/y/z."""
    first = views[0]["mapping"]
    led_count = first["led_count"]
    frame_h = first["frame_height"]
    offsets = _vertical_offsets(views)

    observations: dict[int, list[tuple[float, float, float, float]]] = {
        i: [] for i in range(led_count)
    }
    all_obs: list[tuple[float, float]] = []
    for view, y_off in zip(views, offsets):
        m = view["mapping"]
        if auto_center:
            xs = [p["x"] for p in m["points"] if p.get("found")]
            cx = (min(xs) + max(xs)) / 2.0 if xs else m["frame_width"] / 2.0
        else:
            cx = m["frame_width"] / 2.0
        for i, p in _found(m).items():
            u = p["x"] - cx
            y = p["y"] + y_off
            observations[i].append((math.radians(view["angle"]), u, y, view["angle"]))
            all_obs.append((y, abs(u)))

    band = 0.05 * frame_h

    def radius_at(y: float) -> float:
        near = [u for yy, u in all_obs if abs(yy - y) <= band]
        return max(near) if near else 1.0

    results = []
    for i in range(led_count):
        obs = observations[i]
        if not obs:
            results.append({"index": i, "found": False, "x": None, "y": None,
                            "z": None, "views": [], "exact": False})
            continue
        y = sum(o[2] for o in obs) / len(obs)
        solved = _solve_xz([(a, u) for a, u, _y, _v in obs])
        exact = solved is not None
        if solved is None:
            a, u, _y, _v = obs[0]
            r = radius_at(y)
            d = math.sqrt(max(r * r - u * u, 0.0))
            solved = (u * math.cos(a) + d * math.sin(a),
                      -u * math.sin(a) + d * math.cos(a))
        x, z = solved
        results.append({"index": i, "found": True, "x": round(x, 1),
                        "y": round(frame_h - y, 1), "z": round(z, 1),
                        "views": [o[3] for o in obs], "exact": exact})
    return results


def unwrap(points3d: list[dict[str, Any]], frame_w: int, frame_h: int) -> dict[str, Any]:
    """Cylindrical unwrap into a raw 2D mapping: x = angle, y = height."""
    pts = []
    for p in points3d:
        if not p["found"]:
            pts.append({"index": p["index"], "x": None, "y": None, "found": False})
            continue
        angle = math.degrees(math.atan2(p["x"], p["z"]))
        pts.append({"index": p["index"],
                    "x": int(round((angle + 180.0) / 360.0 * frame_w)),
                    "y": int(round(frame_h - p["y"])), "found": True})
    return {"led_count": len(pts), "frame_width": frame_w,
            "frame_height": frame_h, "points": pts}


def raw_2d_mapping(views: list[dict[str, Any]], auto_center: bool = False) -> dict[str, Any]:
    """The 2D mapping used for ledmap/pixel_mapper output: the single view
    itself, or the unwrapped combination of several views."""
    if len(views) == 1:
        return views[0]["mapping"]
    m = views[0]["mapping"]
    return unwrap(combine_views(views, auto_center), m["frame_width"], m["frame_height"])


def _grid_cells(mapping: dict[str, Any], width: int, height: int):
    pts = [p for p in mapping["points"] if p.get("found")]
    if not pts:
        raise ValueError("No detected LEDs - nothing to map.")
    xs = [p["x"] for p in pts]
    ys = [p["y"] for p in pts]
    min_x, min_y = min(xs), min(ys)
    x_range = max(max(xs) - min_x, 1)
    y_range = max(max(ys) - min_y, 1)
    for p in pts:
        gx = min(max(round((p["x"] - min_x) / x_range * (width - 1)), 0), width - 1)
        gy = min(max(round((p["y"] - min_y) / y_range * (height - 1)), 0), height - 1)
        yield p["index"], gx, gy


def build_ledmap(mapping: dict[str, Any], width: int, height: int) -> tuple[list[int], int]:
    """WLED ledmap: map[i] = row-major cell of the i-th wired LED, -1 if
    unmapped. Returns (map, number of cell collisions)."""
    ledmap = [-1] * mapping["led_count"]
    occupied: set[int] = set()
    collisions = 0
    for index, gx, gy in _grid_cells(mapping, width, height):
        cell = gy * width + gx
        if cell in occupied:
            collisions += 1
        occupied.add(cell)
        ledmap[index] = cell
    return ledmap, collisions


def render_pixel_mapper(mapping: dict[str, Any], width: int, height: int) -> tuple[str, int]:
    """ESPHome addressable_light display pixel_mapper lambda body."""
    grid = [[-1] * width for _ in range(height)]
    collisions = 0
    for index, gx, gy in _grid_cells(mapping, width, height):
        if grid[gy][gx] != -1:
            collisions += 1
        grid[gy][gx] = index
    rows = ["    { " + ", ".join(str(v) for v in row) + " }," for row in grid]
    text = (
        f"static const int16_t PIXEL_MAP[{height}][{width}] = {{\n"
        + "\n".join(rows)
        + f"\n}};\nif (x < 0 || x >= {width} || y < 0 || y >= {height}) return -1;\n"
        "return PIXEL_MAP[y][x];"
    )
    return text, collisions


def ledmap_json(ledmap: list[int]) -> str:
    return json.dumps({"map": ledmap})
