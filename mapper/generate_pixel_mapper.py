#!/usr/bin/env python3
"""
Turn a raw capture_map.py mapping (LED index -> raw camera pixel x,y) into:
  - a normalized integer grid (width x height) of LED indices
  - a ready-to-paste C++ pixel_mapper lambda for ESPHome's addressable_light
    display component (https://esphome.io/components/display/addressable_light)
  - the same grid as JSON, for use in your own custom effect lambdas

LEDs that weren't detected during capture (found: false) are left out of the
grid - any empty grid cell keeps the value -1 ("no LED here").

On a collision (two LEDs landing in the same grid cell because --width/
--height is coarser than the physical layout warrants), the later LED
index wins and a warning is printed.
"""
import argparse
import json
from pathlib import Path


def build_grid(mapping, width, height):
    points = [p for p in mapping["points"] if p["found"]]
    if not points:
        raise ValueError("No detected LEDs in this mapping - nothing to grid.")

    xs = [p["x"] for p in points]
    ys = [p["y"] for p in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    x_range = max(max_x - min_x, 1)
    y_range = max(max_y - min_y, 1)

    grid = [[-1 for _ in range(width)] for _ in range(height)]
    collisions = 0
    for p in points:
        gx = round((p["x"] - min_x) / x_range * (width - 1))
        gy = round((p["y"] - min_y) / y_range * (height - 1))
        gx = min(max(gx, 0), width - 1)
        gy = min(max(gy, 0), height - 1)
        if grid[gy][gx] != -1:
            collisions += 1
        grid[gy][gx] = p["index"]

    if collisions:
        print(
            f"Warning: {collisions} grid cell collision(s) - try a larger "
            "--width/--height for finer resolution if this matters for your layout."
        )

    return grid


def render_cpp(grid, width, height):
    rows = ["    { " + ", ".join(str(v) for v in row) + " }," for row in grid]
    body = "\n".join(rows)
    return (
        f"static const int16_t PIXEL_MAP[{height}][{width}] = {{\n"
        f"{body}\n"
        f"}};\n"
        f"if (x < 0 || x >= {width} || y < 0 || y >= {height}) return -1;\n"
        f"return PIXEL_MAP[y][x];"
    )


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("mapping_file", help="Raw mapping JSON produced by capture_map.py")
    p.add_argument("--width", type=int, required=True, help="Target grid width")
    p.add_argument("--height", type=int, required=True, help="Target grid height")
    p.add_argument("--output", help="Optional: also write the grid as JSON here")
    args = p.parse_args()

    mapping = json.loads(Path(args.mapping_file).read_text())
    grid = build_grid(mapping, args.width, args.height)

    print(f"# width: {args.width}  height: {args.height}\n")
    print("# pixel_mapper lambda - paste into your addressable_light display block:\n")
    print(render_cpp(grid, args.width, args.height))

    if args.output:
        out = {"width": args.width, "height": args.height, "grid": grid}
        Path(args.output).write_text(json.dumps(out, indent=2))
        print(f"\nAlso wrote grid JSON to {args.output}")


if __name__ == "__main__":
    main()
