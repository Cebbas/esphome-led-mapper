#!/usr/bin/env python3
"""
Turn a raw capture_map(_wled).py mapping (LED index -> raw camera pixel
x,y) into a WLED `ledmap.json`:
https://github.com/Aircoookie/WLED/wiki/Mapping

WLED's built-in 2D effects assume pixels are wired in row-major order
(index = y * width + x). A ledmap.json remaps your strip's actual wiring
order into that logical order: `map[i]` is the new (row-major) position
for the LED that is i-th in wiring order.

LEDs that weren't detected during capture (found: false) are mapped to
-1, which WLED treats as "no physical pixel here" - the matrix cell stays
dark rather than show whatever happens to be wired to that spot.

On a collision (two LEDs landing in the same grid cell because --width/
--height is coarser than the physical layout warrants), the later LED
(by wiring index) wins and a warning is printed.
"""
import argparse
import json
from pathlib import Path


def build_ledmap(mapping, width, height):
    led_count = mapping["led_count"]
    by_index = {p["index"]: p for p in mapping["points"]}

    found_points = [p for p in mapping["points"] if p["found"]]
    if not found_points:
        raise ValueError("No detected LEDs in this mapping - nothing to map.")

    xs = [p["x"] for p in found_points]
    ys = [p["y"] for p in found_points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    x_range = max(max_x - min_x, 1)
    y_range = max(max_y - min_y, 1)

    ledmap = [-1] * led_count
    occupied = {}
    collisions = 0
    for i in range(led_count):
        p = by_index.get(i)
        if p is None or not p["found"]:
            continue
        gx = round((p["x"] - min_x) / x_range * (width - 1))
        gy = round((p["y"] - min_y) / y_range * (height - 1))
        gx = min(max(gx, 0), width - 1)
        gy = min(max(gy, 0), height - 1)
        new_index = gy * width + gx
        if new_index in occupied:
            collisions += 1
        occupied[new_index] = i
        ledmap[i] = new_index

    if collisions:
        print(
            f"Warning: {collisions} grid cell collision(s) - a larger "
            "--width/--height gives finer resolution if this matters for your layout."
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

    Path(args.output).write_text(
        json.dumps({"width": args.width, "height": args.height, "map": ledmap})
    )
    mapped = sum(1 for v in ledmap if v != -1)
    print(
        f"Wrote {args.output}: {mapped}/{len(ledmap)} LEDs mapped into a "
        f"{args.width}x{args.height} grid."
    )
    print(
        "\nUpload this file to the device at http://<device-ip>/edit as "
        "ledmap1.json, then in WLED: Config > 2D Configuration, set the "
        "matrix width/height to match, reboot, and select ledmap 1."
    )


if __name__ == "__main__":
    main()
