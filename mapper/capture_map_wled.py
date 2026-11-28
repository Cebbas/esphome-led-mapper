#!/usr/bin/env python3
"""
WLED backend for the same mapping idea as capture_map.py: step through
every LED on a WLED-controlled addressable strip, capture a camera frame
for each one, and record the (x, y) pixel position of the brightest point.

Drives the strip entirely through WLED's existing JSON API
(https://kno.wled.ge/interfaces/json-api/) - no firmware changes needed,
just stock WLED. Produces the same raw mapping JSON format as
capture_map.py, so either capture script can feed either generator script.

Run this in a dim/dark room - ambient light will confuse brightest-pixel
detection, the same requirement camera-based mapping tools like Twinkly's
app or xLights' pixel mapper have.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import requests

from structured_light import find_brightest_point


def wled_post(host, payload, timeout=5):
    resp = requests.post(f"http://{host}/json/state", json=payload, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def set_pixel(host, segment_id, index, rgb):
    wled_post(host, {"seg": [{"id": segment_id, "i": [index, list(rgb)]}]})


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
    """Discard a couple of frames so camera auto-exposure/auto-focus has
    settled, then return the next one."""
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

    # Reference photo (all LEDs lit) for visualize_mapping.py --background.
    for index in range(args.num_leds):
        set_pixel(args.host, args.segment_id, index, (255, 255, 255))
    time.sleep(args.settle_time)
    reference_frame = grab_stable_frame(cap)
    if reference_frame is not None:
        reference_path = args.reference_photo or str(
            Path(args.output).with_name(Path(args.output).stem + "_reference.jpg")
        )
        cv2.imwrite(reference_path, reference_frame)
        print(f"Saved reference photo to {reference_path} (use it with visualize_mapping.py)")
    clear_segment(args.host, args.segment_id, args.num_leds)
    time.sleep(args.settle_time)

    points = []
    for index in range(args.num_leds):
        set_pixel(args.host, args.segment_id, index, (255, 255, 255))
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

        points.append(
            {
                "index": index,
                "x": x,
                "y": y,
                "found": found,
                "brightness": float(brightness),
            }
        )

        set_pixel(args.host, args.segment_id, index, (0, 0, 0))

        status = "OK  " if found else "MISS"
        print(f"[{index + 1}/{args.num_leds}] {status}  "
              f"x={x} y={y} brightness={brightness:.0f}")

    clear_segment(args.host, args.segment_id, args.num_leds)
    release_segment(args.host, args.segment_id)
    cap.release()

    missed = [p["index"] for p in points if not p["found"]]
    if missed:
        print(
            f"\n{len(missed)} LED(s) not detected: {missed}\n"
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
    p.add_argument("--settle-time", type=float, default=0.25,
                   help="Seconds to wait after lighting a pixel before capturing (default 0.25)")
    p.add_argument("--brightness-threshold", type=float, default=150.0,
                   help="Minimum brightness (0-255) to count a detection as found (default 150)")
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
