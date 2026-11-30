"""Synthetic checks for custom_components/led_mapper/mapping.py.

Loads the module by path so Home Assistant does not need to be installed:
    python3 tests/test_mapping.py
"""
import importlib.util
import json
import math
import pathlib
import random

spec = importlib.util.spec_from_file_location(
    "mapping", pathlib.Path(__file__).parent.parent / "custom_components/led_mapper/mapping.py")
mapping = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mapping)

N, W, H = 150, 640, 480
random.seed(1)


def led_xyz(i):
    t = i / (N - 1)
    r = 120 * (1 - t) + 10
    a = i * 0.9
    return r * math.sin(a), 40 + t * 380, r * math.cos(a)  # x, y(up), z


def view(angle_deg):
    a = math.radians(angle_deg)
    pts = []
    for i in range(N):
        x, y, z = led_xyz(i)
        u = x * math.cos(a) - z * math.sin(a)
        depth = x * math.sin(a) + z * math.cos(a)
        visible = depth > -10
        pts.append({"index": i, "found": visible,
                    "x": W / 2 + u if visible else None,
                    "y": H - y if visible else None})
    return {"led_count": N, "frame_width": W, "frame_height": H, "points": pts}


# --- outlier rejection -----------------------------------------------------
m = view(0)
# reflections: far away from the chain. Pick LEDs whose wiring neighbours
# are both visible (with big hidden gaps the filter is deliberately lenient).
vis = {q["index"] for q in m["points"] if q["found"]}
bad = [i for i in range(10, N - 10, 1) if {i - 1, i, i + 1} <= vis][::12][:4]
assert len(bad) >= 3, bad
for i in bad:
    m["points"][i].update(found=True, x=30.0, y=30.0)
cleaned, rej = mapping.reject_outliers(m)
assert set(bad) <= {p["index"] for p in cleaned["points"] if not p["found"]}, "outliers kept"
assert rej >= len(bad), rej
good_lost = [p["index"] for p in cleaned["points"]
             if not p["found"] and m["points"][p["index"]]["found"] and p["index"] not in bad]
assert len(good_lost) <= 2, f"too many good LEDs rejected: {good_lost}"
print("outliers rejected:", rej, "good lost:", good_lost)

# --- interpolation + kinds ---------------------------------------------------
m2 = view(0)
for i in (60, 61, 62):
    m2["points"][i].update(found=False, x=None, y=None)
views = [{"angle": 0, "mapping": m2}]
pts = mapping.single_view_points(m2)
kinds = {p["index"]: p["kind"] for p in pts}
assert kinds[61] == "interpolated", kinds[61]
assert kinds[10] in ("measured", "interpolated", "missing")
raw = mapping.raw_2d_mapping(views)
assert raw["points"][61]["found"], "single view raw 2D not interpolated"
print("interpolated ok")

# --- multi-view kinds --------------------------------------------------------
vs = [{"angle": a, "mapping": view(a)} for a in (0, 90, 180, 270)]
pts3 = mapping.combine_views(vs)
counts = {}
for p in pts3:
    counts[p["kind"]] = counts.get(p["kind"], 0) + 1
print("4-view kinds:", counts)
assert counts.get("measured", 0) > 100

# --- ledmap output -----------------------------------------------------------
# WLED: map[cell] = physical LED index, one entry per grid cell, -1 = gap.
lm, coll = mapping.build_ledmap(raw, 16, 16)
assert len(lm) == 16 * 16, len(lm)
placed = [v for v in lm if v != -1]
assert len(placed) == len(set(placed)), "an LED appears twice"
assert len(placed) + coll == sum(1 for p in raw["points"] if p["found"])
text = mapping.ledmap_json(lm, 16, 16)
data = json.loads(text)
assert list(data)[:2] == ["width", "height"], "width/height must precede map"
assert data["width"] == 16 and data["height"] == 16 and len(data["map"]) == 256
assert mapping.LEDMAP_FILENAME == "ledmap1.json"
# a cell holds the LED that was gridded there
cells = {i: (gx, gy) for i, gx, gy in mapping._grid_cells(raw, 16, 16)}
for cell, led in enumerate(lm):
    if led != -1:
        assert cells[led] == (cell % 16, cell // 16)
print("ledmap ok, collisions", coll)

# --- grid suggestion ---------------------------------------------------------
g = mapping.suggest_grid(raw)
lm2, coll2 = mapping.build_ledmap(raw, g["width"], g["height"])
assert coll2 <= max(1, int(0.01 * len(placed))) + 1, (g, coll2)
assert g["width"] * g["height"] < 40000
print("suggested grid:", g)

# --- height ordering ----------------------------------------------------------
order = mapping.height_ledmap(raw)
assert sorted(order) == list(range(N)), "height map must be a permutation"
ys = {p["index"]: p["y"] for p in raw["points"] if p["found"]}
seq = [ys[i] for i in order if i in ys]
assert seq == sorted(seq, reverse=True), "not bottom-first"
print("height ledmap ok")
print("ALL OK")
