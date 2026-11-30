#!/usr/bin/env python3
"""
Turn a raw capture_map(_wled).py mapping (LED index -> raw camera pixel
x,y) into a WLED ledmap file:
https://kno.wled.ge/advanced/mapping/

WLED's 2D effects address pixels in row-major order (cell = y * width + x).
The ledmap has one entry per grid cell, in that order, and each entry is the
physical LED (wiring index) shown in that cell, or -1 where no LED sits.
The file carries width and height so WLED sets the matrix size itself.

If two LEDs land in the same cell (the grid is coarser than the layout
warrants) the lower wiring index keeps the cell, the other stays unmapped,
and a warning is printed - use a larger --width/--height.

Save as ledmap1.json (WLED loads ledmapN.json as map N) and select it with
{"ledmap":1} or in WLED's 2D settings.
"""
import argparse
import json
from pathlib import Path


def build_ledmap(mapping, width, height):
    found_points = [p for p in mapping["points"] if p["found"]]
    if not found_points:
        raise ValueError("No detected LEDs in this mapping - nothing to map.")

    xs = [p["x"] for p in found_points]
    ys = [p["y"] for p in found_points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    x_range = max(max_x - min_x, 1)
    y_range = max(max_y - min_y, 1)

    ledmap = [-1] * (width * height)
    collisions = 0
    for p in sorted(found_points, key=lambda q: q["index"]):
        gx = min(max(round((p["x"] - min_x) / x_range * (width - 1)), 0), width - 1)
        gy = min(max(round((p["y"] - min_y) / y_range * (height - 1)), 0), height - 1)
        cell = gy * width + gx
        if ledmap[cell] != -1:
            collisions += 1
            continue
        ledmap[cell] = p["index"]

    if collisions:
        print(
            f"Warning: {collisions} LED(s) shared a grid cell and are left out - "
            "use a larger --width/--height."
        )

    return ledmap


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("mapping_file", help="Raw mapping JSON from a capture script")
    p.add_argument("--width", type=int, required=True, help="Target matrix width")
    p.add_argument("--height", type=int, required=True, help="Target matrix height")
    p.add_argument("--output", default="ledmap1.json",
                   help="Output file (default: ledmap1.json - WLED loads ledmapN.json as map N)")
    args = p.parse_args()

    mapping = json.loads(Path(args.mapping_file).read_text())
    ledmap = build_ledmap(mapping, args.width, args.height)
    total = mapping["led_count"]

    Path(args.output).write_text(
        json.dumps({"width": args.width, "height": args.height, "map": ledmap})
    )
    mapped = sum(1 for v in ledmap if v != -1)
    print(
        f"Wrote {args.output}: {mapped}/{total} LEDs mapped into a "
        f"{args.width}x{args.height} grid."
    )
    print(
        "\nUpload this file to the device at http://<device-ip>/edit as "
        "ledmap1.json, then in WLED: Config > 2D Configuration, set the "
        "matrix width/height to match, reboot, and select ledmap 1."
    )


if __name__ == "__main__":
    main()
