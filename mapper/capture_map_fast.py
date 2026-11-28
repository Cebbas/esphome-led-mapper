#!/usr/bin/env python3
"""
Fast ESPHome LED position mapping using binary structured light: identifies
every LED's physical position in O(log N) camera captures instead of O(N)
like capture_map.py. For 150 LEDs that's about 9 frames instead of 150, so
mapping takes seconds instead of minutes.

See structured_light.py for how the technique works.

Requires the same ESPHome services as capture_map.py:
  - set_single_pixel(index, red, green, blue)
  - clear_all

Trade-off vs. capture_map.py: needs LEDs to be spaced out enough that the
camera sees several lit at once as *separate* blobs (step 1 below). Any
individual LED the fast method still can't decode (merged blob, too dim,
etc.) is automatically retried one-at-a-time afterwards - the two methods
combine rather than being a strict either/or. Pass --no-retry-missing to
skip that and just report the misses instead.

Writes the exact same raw mapping JSON format as capture_map.py, so it
feeds either generator script unchanged.
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import cv2
from aioesphomeapi import APIClient

from structured_light import decode_blobs, find_blobs, find_brightest_point, num_bits_needed


async def find_services(client):
    _entities, services = await client.list_entities_services()
    by_name = {s.name: s for s in services}
    missing = [n for n in ("set_single_pixel", "clear_all") if n not in by_name]
    if missing:
        raise RuntimeError(
            f"Device is missing expected service(s): {missing}. "
            "Make sure it was flashed from esphome/led-mapper-example.yaml."
        )
    return by_name["set_single_pixel"], by_name["clear_all"]


def light_subset(client, set_single_pixel, on_indices, num_leds):
    """Fire-and-forget every pixel's color for this frame: white if its
    index is in on_indices, black otherwise. No per-pixel wait - these are
    all sent back-to-back, then the caller waits once before capturing."""
    on_set = set(on_indices)
    for i in range(num_leds):
        r = g = b = 255 if i in on_set else 0
        client.execute_service(set_single_pixel, {"index": i, "red": r, "green": g, "blue": b})


def grab_stable_frame(cap, warmup_frames=2):
    frame = None
    for _ in range(warmup_frames + 1):
        ok, frame = cap.read()
        if not ok:
            return None
    return frame


async def capture_mapping(args):
    client = APIClient(
        args.host, args.port, args.password or "", noise_psk=args.encryption_key or None
    )
    await client.connect(login=True)
    try:
        set_single_pixel, clear_all = await find_services(client)

        source = int(args.camera) if args.camera.isdigit() else args.camera
        cap = cv2.VideoCapture(source)
        if not cap.isOpened():
            raise RuntimeError(f"Could not open camera/video source: {args.camera}")
        frame_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        frame_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

        # Step 1: light every LED, find one blob per LED the camera can see.
        light_subset(client, set_single_pixel, range(args.num_leds), args.num_leds)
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
            light_subset(client, set_single_pixel, on, args.num_leds)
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
                light_subset(client, set_single_pixel, [index], args.num_leds)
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

        client.execute_service(clear_all, {})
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
    finally:
        await client.disconnect()


def parse_args():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--host", required=True, help="ESPHome device hostname or IP")
    p.add_argument("--port", type=int, default=6053, help="ESPHome API port (default 6053)")
    p.add_argument("--password", default="", help="Legacy plaintext API password, if used instead of encryption")
    p.add_argument("--encryption-key", default="", help="Base64 native API encryption key (from secrets.yaml's api_key)")
    p.add_argument("--num-leds", type=int, required=True, help="Number of LEDs on the strip")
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
    mapping = asyncio.run(capture_mapping(args))
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(mapping, indent=2))
    found = sum(1 for p in mapping["points"] if p["found"])
    print(f"\nWrote {out_path} ({found}/{mapping['led_count']} LEDs detected)")


if __name__ == "__main__":
    main()
