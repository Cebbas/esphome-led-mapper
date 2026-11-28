#!/usr/bin/env python3
"""
Step through every LED on an ESPHome-controlled addressable strip, capture a
camera frame for each one, and record the (x, y) pixel position of the
brightest point in the frame.

Produces a raw mapping JSON:
{
  "led_count": 150,
  "frame_width": 1280,
  "frame_height": 720,
  "points": [
    {"index": 0, "x": 123, "y": 45, "found": true, "brightness": 241.0},
    {"index": 1, "x": null, "y": null, "found": false, "brightness": 12.0},
    ...
  ]
}

Requires the companion ESPHome config (esphome/led-mapper-example.yaml),
which exposes two native API services:
  - set_single_pixel(index, red, green, blue)
  - clear_all

Run this in a dim/dark room - ambient light will confuse brightest-pixel
detection, the same requirement camera-based mapping tools like Twinkly's
app or xLights' pixel mapper have.
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import cv2
from aioesphomeapi import APIClient


async def find_services(client):
    _entities, services = await client.list_entities_services()
    by_name = {s.name: s for s in services}
    missing = [n for n in ("set_single_pixel", "clear_all") if n not in by_name]
    if missing:
        raise RuntimeError(
            f"Device is missing expected service(s): {missing}. "
            "Make sure it was flashed from esphome/led-mapper-example.yaml "
            "(or a config with equivalent `api: services:` entries)."
        )
    return by_name["set_single_pixel"], by_name["clear_all"]


def grab_stable_frame(cap, warmup_frames=2):
    """Discard a couple of frames so camera auto-exposure/auto-focus has
    settled, then return the next one."""
    frame = None
    for _ in range(warmup_frames + 1):
        ok, frame = cap.read()
        if not ok:
            return None
    return frame


def find_brightest_point(frame, blur_ksize=9):
    """Return ((x, y), brightness) of the brightest spot in the frame.

    Blurs first so a single hot pixel / sensor-noise outlier doesn't win
    over an actual (larger) lit LED blob.
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (blur_ksize, blur_ksize), 0)
    _min_val, max_val, _min_loc, max_loc = cv2.minMaxLoc(blurred)
    return max_loc, max_val


async def capture_mapping(args):
    client = APIClient(
        args.host,
        args.port,
        args.password or "",
        noise_psk=args.encryption_key or None,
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

        # execute_service() is fire-and-forget (no response to await), so a
        # plain time.sleep() between calls is fine here - there's no other
        # concurrent async work competing for the event loop in this script.
        client.execute_service(clear_all, {})
        time.sleep(args.settle_time)

        # Reference photo (all LEDs lit) for visualize_mapping.py --background.
        for index in range(args.num_leds):
            client.execute_service(
                set_single_pixel, {"index": index, "red": 255, "green": 255, "blue": 255}
            )
        time.sleep(args.settle_time)
        reference_frame = grab_stable_frame(cap)
        if reference_frame is not None:
            reference_path = args.reference_photo or str(
                Path(args.output).with_name(Path(args.output).stem + "_reference.jpg")
            )
            cv2.imwrite(reference_path, reference_frame)
            print(f"Saved reference photo to {reference_path} (use it with visualize_mapping.py)")
        client.execute_service(clear_all, {})
        time.sleep(args.settle_time)

        points = []
        for index in range(args.num_leds):
            client.execute_service(
                set_single_pixel,
                {"index": index, "red": 255, "green": 255, "blue": 255},
            )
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

            client.execute_service(
                set_single_pixel,
                {"index": index, "red": 0, "green": 0, "blue": 0},
            )

            status = "OK  " if found else "MISS"
            print(f"[{index + 1}/{args.num_leds}] {status}  "
                  f"x={x} y={y} brightness={brightness:.0f}")

        client.execute_service(clear_all, {})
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
    mapping = asyncio.run(capture_mapping(args))
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(mapping, indent=2))
    found = sum(1 for p in mapping["points"] if p["found"])
    print(f"\nWrote {out_path} ({found}/{mapping['led_count']} LEDs detected)")


if __name__ == "__main__":
    main()
