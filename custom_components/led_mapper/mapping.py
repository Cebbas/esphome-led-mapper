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


MAX_INTERP_GAP = 8      # fill at most this many missing LEDs in a row
OUTLIER_FACTOR = 5.0    # a step this many times the typical step is suspect


def reject_outliers(mapping: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Drop detections that sit far from their neighbours along the wiring.

    The normal LED-to-LED step is learned from the data (median distance
    between consecutive detected LEDs). A detection is rejected when it is
    too far, in proportion to the index gap, from the closest detected
    neighbour on both sides (or the only side it has). Reflections and
    stray lights typically fail this. Returns (new mapping, rejected)."""
    pts = {p["index"]: p for p in mapping["points"] if p.get("found")}
    order = sorted(pts)
    steps = [math.dist((pts[a]["x"], pts[a]["y"]), (pts[b]["x"], pts[b]["y"]))
             for a, b in zip(order, order[1:]) if b - a == 1]
    if len(steps) < 5:
        return mapping, 0
    bound = max(statistics.median(steps) * OUTLIER_FACTOR, 2.0)

    def too_far(i: int, j: int) -> bool:
        d = math.dist((pts[i]["x"], pts[i]["y"]), (pts[j]["x"], pts[j]["y"]))
        return d > bound * abs(i - j)

    rejected: set[int] = set()
    for pos, i in enumerate(order):
        before = order[pos - 1] if pos > 0 else None
        after = order[pos + 1] if pos + 1 < len(order) else None
        flags = [too_far(i, n) for n in (before, after) if n is not None]
        if flags and all(flags):
            rejected.add(i)
    if not rejected:
        return mapping, 0
    new_points = []
    for p in mapping["points"]:
        if p["index"] in rejected:
            new_points.append({"index": p["index"], "x": None, "y": None,
                               "found": False})
        else:
            new_points.append(p)
    return {**mapping, "points": new_points}, len(rejected)


def clean_views(views: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """reject_outliers on every view. Returns (views, total rejected)."""
    out, total = [], 0
    for v in views:
        m, n = reject_outliers(v["mapping"])
        out.append({**v, "mapping": m})
        total += n
    return out, total


def _interpolate_in_place(points: list[dict[str, Any]], keys: tuple[str, ...]) -> int:
    """Fill short runs of missing LEDs between two found neighbours by
    straight-line interpolation along the wiring. Filled points get
    found=True and estimated=True. Returns how many were filled."""
    filled = 0
    known = [i for i, p in enumerate(points) if p.get("found")]
    for a, b in zip(known, known[1:]):
        gap = b - a - 1
        if gap < 1 or gap > MAX_INTERP_GAP:
            continue
        for k in range(1, gap + 1):
            t = k / (gap + 1)
            p = points[a + k]
            for key in keys:
                p[key] = points[a][key] + (points[b][key] - points[a][key]) * t
            p["found"] = True
            p["estimated"] = True
            filled += 1
    return filled


def point_kind(p: dict[str, Any]) -> str:
    """measured / depth_estimated / interpolated / missing, for the preview."""
    if not p.get("found"):
        return "missing"
    if p.get("estimated"):
        return "interpolated"
    return "measured" if p.get("exact", True) else "depth_estimated"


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
    _interpolate_in_place(out, ("x", "y", "z"))
    for p in out:
        p["kind"] = point_kind(p)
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
    _interpolate_in_place(results, ("x", "y", "z"))
    for p in results:
        p["kind"] = point_kind(p)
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
        m = views[0]["mapping"]
        pts = [dict(p) for p in m["points"]]
        _interpolate_in_place(pts, ("x", "y"))
        for p in pts:
            if p.get("estimated"):
                p["x"], p["y"] = int(round(p["x"])), int(round(p["y"]))
        return {**m, "points": pts}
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
    """WLED ledmap: one entry per grid cell in row-major order (y * width + x)
    whose value is the physical LED index shown in that cell, -1 where no LED
    sits. Returns (map, collisions). A collision is a second LED that landed
    in an already taken cell; that LED stays unmapped, so use a larger grid."""
    ledmap = [-1] * (width * height)
    collisions = 0
    for index, gx, gy in sorted(_grid_cells(mapping, width, height)):
        cell = gy * width + gx
        if ledmap[cell] != -1:
            collisions += 1
            continue
        ledmap[cell] = index
    return ledmap, collisions


def suggest_grid(mapping: dict[str, Any], fill: float = 0.55,
                 max_side: int = 512) -> dict[str, Any]:
    """Pick a grid with the same aspect ratio as the mapped area and roughly
    `fill` of the cells occupied, growing it until (almost) no LEDs collide.
    A tree works well around 0.5-0.6; much sparser makes WLED's virtual
    matrix large for no gain."""
    pts = [p for p in mapping["points"] if p.get("found")]
    if not pts:
        raise ValueError("No detected LEDs - nothing to map.")
    xs = [p["x"] for p in pts]
    ys = [p["y"] for p in pts]
    aspect = max(max(xs) - min(xs), 1) / max(max(ys) - min(ys), 1)
    cells = len(pts) / fill
    h = max(2.0, math.sqrt(cells / aspect))
    w = max(2.0, aspect * h)
    allowed = max(0, int(0.01 * len(pts)))
    for _ in range(40):
        gw, gh = min(max_side, round(w)), min(max_side, round(h))
        _map, collisions = build_ledmap(mapping, gw, gh)
        if collisions <= allowed or (gw >= max_side and gh >= max_side):
            break
        w, h = w * 1.08, h * 1.08
    return {"width": gw, "height": gh, "collisions": collisions,
            "fill": round(len(pts) / (gw * gh), 2)}


def height_ledmap(mapping: dict[str, Any]) -> list[int]:
    """1D ledmap that only reorders the strip by height (bottom first), for
    a simple 'effects travel up the tree' result without any 2D setup.
    map[k] = physical LED shown at logical position k. LEDs with no known
    position go last, in wiring order."""
    found = [p for p in mapping["points"] if p.get("found")]
    order = [p["index"] for p in sorted(found, key=lambda p: (-p["y"], p["index"]))]
    seen = set(order)
    order += [i for i in range(mapping["led_count"]) if i not in seen]
    return order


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


# WLED loads ledmap.json as map 0 and ledmapN.json as map N (1-9). Field
# reports say a file named plain ledmap.json can misbehave, so we use slot 1.
LEDMAP_SLOT = 1
LEDMAP_FILENAME = f"ledmap{LEDMAP_SLOT}.json"


def ledmap_json(ledmap: list[int], width: int | None = None,
                height: int | None = None) -> str:
    data: dict[str, Any] = {}
    if width and height:
        data["width"], data["height"] = width, height
    data["map"] = ledmap
    return json.dumps(data)
