#!/usr/bin/env python3
"""
Fast WLED LED position mapping using binary structured light: identifies
every LED's physical position in O(log N) camera captures instead of O(N)
like capture_map_wled.py. For 150 LEDs that's about 9 frames instead of
150, so mapping takes seconds instead of minutes.

See structured_light.py for how the technique works. Unlike the ESPHome
version, each frame here is a single WLED JSON API call (one HTTP POST
sets every pixel for that frame at once via its `i` field), so there's no
per-pixel network round trip at all within a frame.

Trade-off vs. capture_map_wled.py: needs LEDs to be spaced out enough that
the camera sees several lit at once as *separate* blobs (step 1 below).
Any individual LED the fast method still can't decode (merged blob, too
dim, etc.) is automatically retried one-at-a-time afterwards - the two
methods combine rather than being a strict either/or. Pass
--no-retry-missing to skip that and just report the misses instead.

Writes the exact same raw mapping JSON format as capture_map_wled.py, so
it feeds either generator script unchanged.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import requests

from structured_light import decode_blobs, find_blobs, find_brightest_point, num_bits_needed


def wled_post(host, payload, timeout=5):
    resp = requests.post(f"http://{host}/json/state", json=payload, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def light_subset(host, segment_id, on_indices, num_leds):
    """One JSON call sets every pixel for this frame: start from a black
    fill over the whole segment, then override just the LEDs in
    on_indices to white, all in a single `i` array."""
    i_array = [0, num_leds, [0, 0, 0]]
    for idx in on_indices:
        i_array.extend([idx, [255, 255, 255]])
    wled_post(host, {"seg": [{"id": segment_id, "i": i_array}]})


def clear_segment(host, segment_id, num_leds):
    """Blank the strip and freeze the segment. WLED effects redraw every
    pixel each frame, which would wipe pixels set through the `i` field, so
    the segment is frozen (`frz`) after switching to a solid black effect.
    Call release_segment() when done to unfreeze it again."""
    wled_post(
        host,
        {
            "on": True,
            "bri": 255,
            "transition": 0,
            "seg": [{"id": segment_id, "frz": False, "fx": 0, "col": [[0, 0, 0]]}],
        },
    )
    time.sleep(0.1)
    wled_post(host, {"seg": [{"id": segment_id, "frz": True}]})
    wled_post(host, {"seg": [{"id": segment_id, "i": [0, num_leds, [0, 0, 0]]}]})


def release_segment(host, segment_id):
    wled_post(host, {"seg": [{"id": segment_id, "frz": False}]})


def grab_stable_frame(cap, warmup_frames=2):
    frame = None
    for _ in range(warmup_frames + 1):
        ok, frame = cap.read()
        if not ok:
            return None
    return frame


def capture_mapping(args):
    source = int(args.camera) if args.camera.isdigit() else args.camera
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open camera/video source: {args.camera}")
    frame_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    frame_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    clear_segment(args.host, args.segment_id, args.num_leds)
    time.sleep(args.settle_time)

    # Step 1: light every LED, find one blob per LED the camera can see.
    light_subset(args.host, args.segment_id, range(args.num_leds), args.num_leds)
    time.sleep(args.settle_time)
    frame = grab_stable_frame(cap)
    if frame is None:
        raise RuntimeError("Could not grab a frame for blob detection.")
    blobs = find_blobs(frame, args.brightness_threshold)
    print(
        f"Detected {len(blobs)} blob(s) for {args.num_leds} LEDs "
        "(expect roughly one per visible LED - fewer means some LEDs "
        "merged into one blob or weren't bright enough)."
    )

    reference_path = args.reference_photo or str(
        Path(args.output).with_name(Path(args.output).stem + "_reference.jpg")
    )
    cv2.imwrite(reference_path, frame)
    print(f"Saved reference photo to {reference_path} (use it with visualize_mapping.py)")

    # Step 2: one frame per bit, sampling each blob's brightness there.
    nbits = num_bits_needed(args.num_leds)
    bit_planes = []
    for bit in range(nbits):
        on = [i for i in range(args.num_leds) if (i >> bit) & 1]
        light_subset(args.host, args.segment_id, on, args.num_leds)
        time.sleep(args.settle_time)
        bit_planes.append(grab_stable_frame(cap))
        print(f"Captured bit plane {bit + 1}/{nbits}")

    points = decode_blobs(blobs, bit_planes, args.brightness_threshold, args.num_leds)
    missed = [p["index"] for p in points if not p["found"]]

    if missed and not args.no_retry_missing:
        print(
            f"\n{len(missed)} LED(s) not decoded by the fast method - "
            "retrying those one at a time..."
        )
        for index in missed:
            light_subset(args.host, args.segment_id, [index], args.num_leds)
            time.sleep(args.settle_time)
            frame = grab_stable_frame(cap)
            found = False
            x = y = None
            brightness = 0.0
            if frame is not None:
                (px, py), brightness = find_brightest_point(frame)
                if brightness >= args.brightness_threshold:
                    x, y = int(px), int(py)
                    found = True
            points[index] = {
                "index": index,
                "x": x,
                "y": y,
                "found": found,
                "brightness": float(brightness),
            }
            status = "OK  " if found else "MISS"
            print(f"  retry [{index}] {status}  x={x} y={y} brightness={brightness:.0f}")
        missed = [p["index"] for p in points if not p["found"]]

    clear_segment(args.host, args.segment_id, args.num_leds)
    release_segment(args.host, args.segment_id)
    cap.release()

    if missed:
        print(
            f"\n{len(missed)} LED(s) still not detected: {missed}\n"
            "Try a darker room, a lower --brightness-threshold, or a "
            "longer --settle-time, then re-run.",
            file=sys.stderr,
        )

    return {
        "led_count": args.num_leds,
        "frame_width": frame_w,
        "frame_height": frame_h,
        "points": points,
    }


def parse_args():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--host", required=True, help="WLED device hostname or IP (no http://)")
    p.add_argument("--segment-id", type=int, default=0, help="WLED segment id to address (default 0)")
    p.add_argument("--num-leds", type=int, required=True, help="Number of LEDs in the segment")
    p.add_argument("--camera", required=True, help="Camera index (e.g. 0) or path to a video file")
    p.add_argument("--settle-time", type=float, default=0.3,
                   help="Seconds to wait after a pattern change before capturing (default 0.3)")
    p.add_argument("--brightness-threshold", type=float, default=150.0,
                   help="Minimum brightness (0-255) to count as lit (default 150)")
    p.add_argument("--no-retry-missing", action="store_true",
                   help="Don't fall back to one-at-a-time capture for LEDs the fast "
                        "method couldn't decode (default: do retry them)")
    p.add_argument("--reference-photo",
                   help="Where to save the all-LEDs-lit reference photo "
                        "(default: <output>_reference.jpg) - feed it to "
                        "visualize_mapping.py --background to check the result")
    p.add_argument("--output", required=True, help="Path to write the raw mapping JSON to")
    return p.parse_args()


def main():
    args = parse_args()
    mapping = capture_mapping(args)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(mapping, indent=2))
    found = sum(1 for p in mapping["points"] if p["found"])
    print(f"\nWrote {out_path} ({found}/{mapping['led_count']} LEDs detected)")


if __name__ == "__main__":
    main()
