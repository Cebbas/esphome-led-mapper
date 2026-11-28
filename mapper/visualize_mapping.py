#!/usr/bin/env python3
"""
Render a raw LED mapping as an image you can eyeball, similar to the
preview Twinkly's app shows right after mapping: each detected LED's
position plotted as a numbered dot, so you can immediately spot anything
that landed in the wrong place - instead of only finding out once a
position-based effect looks wrong.

Two ways to use it:
  --background <photo.jpg>   overlay dots on an actual photo of your
                              lights. The capture scripts save one of
                              these automatically next to the mapping
                              JSON (<name>_reference.jpg) - pass that.
  (no --background)          plot on a plain dark canvas sized to the
                              raw mapping's frame_width/frame_height
                              instead.

Consecutive LEDs in wiring order (index i and i+1) are joined with a thin
line, so a cable run that loops back oddly or jumps across the layout is
visible at a glance - the same kind of sanity check Twinkly's own preview
gives you.

Usage:
    python visualize_mapping.py ../mappings/tree.json
    python visualize_mapping.py ../mappings/tree.json \\
        --background ../mappings/tree_reference.jpg --show
"""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np


def load_background(mapping, background_path):
    if background_path:
        img = cv2.imread(str(background_path))
        if img is None:
            raise RuntimeError(f"Could not read background image: {background_path}")
        return img
    w = mapping.get("frame_width") or 800
    h = mapping.get("frame_height") or 600
    return np.zeros((h, w, 3), dtype=np.uint8)


def draw_mapping(mapping, background):
    img = background.copy()
    points_by_index = {p["index"]: p for p in mapping["points"]}
    found = [p for p in mapping["points"] if p["found"]]
    missing = [p["index"] for p in mapping["points"] if not p["found"]]

    # Join consecutive wiring-order LEDs so an odd cable run/skip is
    # visible at a glance.
    for i in range(mapping["led_count"] - 1):
        a, b = points_by_index.get(i), points_by_index.get(i + 1)
        if a and b and a["found"] and b["found"]:
            cv2.line(img, (a["x"], a["y"]), (b["x"], b["y"]), (90, 90, 90), 1, cv2.LINE_AA)

    for p in found:
        cv2.circle(img, (p["x"], p["y"]), 6, (0, 255, 0), -1, cv2.LINE_AA)
        cv2.circle(img, (p["x"], p["y"]), 6, (0, 0, 0), 1, cv2.LINE_AA)
        cv2.putText(
            img, str(p["index"]), (p["x"] + 8, p["y"] - 8),
            cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 0), 1, cv2.LINE_AA,
        )

    summary = f"{len(found)}/{mapping['led_count']} mapped"
    if missing:
        shown = missing if len(missing) <= 20 else missing[:20] + ["..."]
        summary += f" - missing: {shown}"
    cv2.putText(
        img, summary, (10, img.shape[0] - 12),
        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA,
    )
    return img


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("mapping_file", help="Raw mapping JSON from a capture script")
    p.add_argument(
        "--background",
        help="Optional photo to overlay dots on (e.g. the <name>_reference.jpg "
             "a capture script saved alongside the mapping JSON)",
    )
    p.add_argument(
        "--output", default=None,
        help="Where to save the preview image (default: <mapping_file>_preview.png)",
    )
    p.add_argument(
        "--show", action="store_true",
        help="Also open a window to view it (needs a display)",
    )
    args = p.parse_args()

    mapping_path = Path(args.mapping_file)
    mapping = json.loads(mapping_path.read_text())
    background = load_background(mapping, args.background)
    preview = draw_mapping(mapping, background)

    out_path = (
        Path(args.output) if args.output
        else mapping_path.with_name(mapping_path.stem + "_preview.png")
    )
    cv2.imwrite(str(out_path), preview)

    found = sum(1 for p in mapping["points"] if p["found"])
    print(f"{found}/{mapping['led_count']} LEDs mapped. Wrote preview to {out_path}")

    if args.show:
        cv2.imshow("LED mapping preview", preview)
        cv2.waitKey(0)
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
