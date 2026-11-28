#!/usr/bin/env python3
"""
Combine several single-view mappings (one capture run per camera angle
around the tree) into a 3D mapping, plus an "unwrapped" 2D mapping
(angle around the tree x height) that the existing 2D generators accept.

How to capture the views: leave the tree and strip untouched, move the
camera in a circle around it (same height, same distance, same zoom, aimed
at the middle of the tree) and run any capture script once per position,
e.g. 4 times at 0, 90, 180 and 270 degrees, writing tree_0.json,
tree_90.json, ... Angle 0 is wherever you start; the direction you walk
around the tree defines positive angles (use the same direction for all).

How they are combined (orthographic approximation - far away camera + zoom
beats close-up wide-angle here):
  - Height is shared between all views, so each LED's height is just its
    image y (views are nudged vertically to agree where they overlap).
  - A view at angle A sees horizontal position u = X*cos(A) - Z*sin(A).
    An LED seen from two or more non-opposite views is solved for X and Z
    by least squares.
  - An LED seen from only one view (or only opposite ones) can't be solved
    exactly; since the camera can only see it if it is on the camera-facing
    side, its depth is estimated from the tree radius at that height.

Outputs:
  <out>.json            3D mapping: per LED x, y (up), z in pixels around
                        the tree axis, plus which views saw it.
  <out>_unwrapped.json  Same LEDs as an ordinary raw 2D mapping
                        (x = angle around the tree, y = height), so
                        generate_wled_ledmap.py / generate_pixel_mapper.py
                        work on it unchanged.

Usage:
    python combine_views.py --view 0=../mappings/tree_0.json \\
        --view 90=../mappings/tree_90.json --view 180=../mappings/tree_180.json \\
        --view 270=../mappings/tree_270.json --output ../mappings/tree_3d.json
"""
import argparse
import json
import math
import statistics
from pathlib import Path


def parse_view(text):
    try:
        angle, path = text.split("=", 1)
        return float(angle), Path(path)
    except ValueError:
        raise argparse.ArgumentTypeError("use ANGLE=FILE, e.g. 90=tree_90.json")


def load_views(view_args):
    views = []
    for angle, path in view_args:
        mapping = json.loads(path.read_text())
        views.append({"angle": angle, "mapping": mapping, "path": path})
    counts = {v["mapping"]["led_count"] for v in views}
    if len(counts) != 1:
        raise ValueError(f"Views disagree on led_count: {sorted(counts)}")
    return views


def points_by_index(mapping):
    return {p["index"]: p for p in mapping["points"] if p["found"]}


def view_center_x(view, auto_center):
    mapping = view["mapping"]
    if auto_center:
        xs = [p["x"] for p in mapping["points"] if p["found"]]
        return (min(xs) + max(xs)) / 2.0
    return mapping["frame_width"] / 2.0


def vertical_offsets(views):
    """Per-view y offset so views agree on the height of LEDs they share.
    The first view is the reference; each later view is aligned against
    whichever already-aligned view shares the most LEDs with it (opposite
    views often share none, so they chain via a side view)."""
    adjusted = [{i: p["y"] for i, p in points_by_index(views[0]["mapping"]).items()}]
    offsets = [0.0]
    for view in views[1:]:
        pts = points_by_index(view["mapping"])
        best = []
        for ref in adjusted:
            diffs = [ref[i] - pts[i]["y"] for i in ref if i in pts]
            if len(diffs) > len(best):
                best = diffs
        if len(best) >= 3:
            offset = statistics.median(best)
        else:
            offset = 0.0
            print(f"Warning: view {view['angle']:g} shares <3 LEDs with the "
                  "earlier views, not aligning its height.")
        offsets.append(offset)
        adjusted.append({i: p["y"] + offset for i, p in pts.items()})
    return offsets


def solve_xz(observations):
    """observations: list of (angle_rad, u). Least squares for X, Z in
    u = X*cos(a) - Z*sin(a). Returns (X, Z) or None if under-determined."""
    m00 = m01 = m11 = b0 = b1 = 0.0
    for a, u in observations:
        c, s = math.cos(a), -math.sin(a)  # row = (c, s) with s = -sin(a)
        m00 += c * c
        m01 += c * s
        m11 += s * s
        b0 += c * u
        b1 += s * u
    det = m00 * m11 - m01 * m01
    if det < 1e-6:
        return None
    return (m11 * b0 - m01 * b1) / det, (m00 * b1 - m01 * b0) / det


def combine(views, auto_center):
    led_count = views[0]["mapping"]["led_count"]
    frame_w = views[0]["mapping"]["frame_width"]
    frame_h = views[0]["mapping"]["frame_height"]
    y_offsets = vertical_offsets(views)

    # observations[i] = list of (angle_rad, u, y_adjusted, view_angle)
    observations = {i: [] for i in range(led_count)}
    all_obs = []  # (y, |u|) for tree-radius estimation
    for view, y_off in zip(views, y_offsets):
        cx = view_center_x(view, auto_center)
        for i, p in points_by_index(view["mapping"]).items():
            u = p["x"] - cx
            y = p["y"] + y_off
            observations[i].append((math.radians(view["angle"]), u, y, view["angle"]))
            all_obs.append((y, abs(u)))

    band = 0.05 * frame_h

    def radius_at(y):
        near = [u for yy, u in all_obs if abs(yy - y) <= band]
        return max(near) if near else 1.0

    results = []
    for i in range(led_count):
        obs = observations[i]
        if not obs:
            results.append({"index": i, "found": False, "x": None, "y": None,
                            "z": None, "views": []})
            continue
        y = sum(o[2] for o in obs) / len(obs)
        solved = solve_xz([(a, u) for a, u, _y, _v in obs])
        exact = solved is not None
        if solved is None:
            # Depth from the camera-facing side of the tree at this height.
            a, u, _y, _v = obs[0]
            r = radius_at(y)
            d = math.sqrt(max(r * r - u * u, 0.0))
            # right vector (cos a, -sin a), toward-camera vector (sin a, cos a)
            solved = (u * math.cos(a) + d * math.sin(a),
                      -u * math.sin(a) + d * math.cos(a))
        x, z = solved
        results.append({
            "index": i, "found": True, "x": round(x, 1),
            "y": round(frame_h - y, 1),  # up is positive
            "z": round(z, 1), "views": [o[3] for o in obs], "exact": exact,
        })
    return results, frame_w, frame_h


def unwrap(results, frame_w, frame_h):
    """Cylindrical unwrap: x = angle around the tree, y = image-style height
    (down is positive) so it matches the raw 2D mapping convention."""
    points = []
    for p in results:
        if not p["found"]:
            points.append({"index": p["index"], "x": None, "y": None,
                           "found": False, "brightness": 0.0})
            continue
        angle = math.degrees(math.atan2(p["x"], p["z"]))  # 0 = facing view 0
        points.append({
            "index": p["index"],
            "x": int(round((angle + 180.0) / 360.0 * frame_w)),
            "y": int(round(frame_h - p["y"])),
            "found": True,
            "brightness": 255.0,
        })
    return {"led_count": len(points), "frame_width": frame_w,
            "frame_height": frame_h, "points": points}


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--view", action="append", type=parse_view, required=True,
                   help="ANGLE=FILE, one per camera position (at least 2)")
    p.add_argument("--auto-center", action="store_true",
                   help="Take the tree axis in each view as the midpoint of its "
                        "detected LEDs instead of the image center")
    p.add_argument("--output", required=True, help="Path for the 3D mapping JSON")
    args = p.parse_args()

    if len(args.view) < 2:
        p.error("need at least two --view entries")

    views = load_views(args.view)
    results, frame_w, frame_h = combine(views, args.auto_center)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({
        "led_count": len(results), "units": "pixels",
        "views": [v["angle"] for v in views], "points": results,
    }, indent=2))

    unwrapped_path = out_path.with_name(out_path.stem + "_unwrapped.json")
    unwrapped_path.write_text(json.dumps(unwrap(results, frame_w, frame_h), indent=2))

    found = [r for r in results if r["found"]]
    exact = sum(1 for r in found if r["exact"])
    print(f"{len(found)}/{len(results)} LEDs placed in 3D "
          f"({exact} solved from multiple views, {len(found) - exact} depth-estimated).")
    missing = [r["index"] for r in results if not r["found"]]
    if missing:
        print(f"Not seen in any view: {missing}")
    print(f"Wrote {out_path} and {unwrapped_path}")


if __name__ == "__main__":
    main()
