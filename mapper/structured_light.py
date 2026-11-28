"""
Shared binary/Gray-code structured-light helpers for fast LED position
mapping: identify every LED's physical position in O(log N) camera
captures instead of O(N) (one capture per LED, like capture_map.py).

How it works:
1. Light every LED at once and capture one frame. Thresholding +
   connected-component analysis finds one blob centroid per LED that's
   actually visible to the camera - this gives positions, but not yet
   which blob belongs to which LED index.
2. For each bit of the LED index (ceil(log2(num_leds)) of them), light
   only the LEDs whose index has that bit set to 1, capture one frame,
   and sample the brightness at each previously-found centroid to read
   that blob's bit as 0 or 1.
3. Each blob's sampled bits, read in order, spell out its LED index in
   binary - decode and you have {index: (x, y)} for every LED, using
   ceil(log2(N)) + 1 camera captures total instead of N.

Trade-off vs. one-LED-at-a-time capture: step 1 needs the camera to see
LEDs lit at once as separate blobs. If your LEDs are packed too densely
for that (adjacent LEDs blur into one blob), fall back to the slower
one-at-a-time capture script instead.

This is a simple single-pattern version (no complementary/inverse frames
for ambient-light robustness) - see README "Next steps" for that
refinement.
"""
import math

import cv2
import numpy as np


def find_blobs(frame, brightness_threshold, min_area=1):
    """Return a list of (x, y) centroids of bright blobs in the frame."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    _ret, mask = cv2.threshold(blurred, brightness_threshold, 255, cv2.THRESH_BINARY)
    num_labels, _labels, stats, centroids = cv2.connectedComponentsWithStats(
        mask, connectivity=8
    )
    blobs = []
    for label in range(1, num_labels):  # label 0 is the background
        if stats[label, cv2.CC_STAT_AREA] < min_area:
            continue
        cx, cy = centroids[label]
        blobs.append((float(cx), float(cy)))
    return blobs


def sample_brightness(frame, x, y, radius=3):
    """Average grayscale brightness in a small patch around (x, y)."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    x0, x1 = max(0, int(x) - radius), min(w, int(x) + radius + 1)
    y0, y1 = max(0, int(y) - radius), min(h, int(y) + radius + 1)
    patch = gray[y0:y1, x0:x1]
    if patch.size == 0:
        return 0.0
    return float(np.mean(patch))


def find_brightest_point(frame, blur_ksize=9):
    """Return ((x, y), brightness) of the single brightest spot in the
    frame. Used for one-at-a-time fallback capture of individual LEDs
    (only one LED lit, so no blob-matching ambiguity)."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (blur_ksize, blur_ksize), 0)
    _min_val, max_val, _min_loc, max_loc = cv2.minMaxLoc(blurred)
    return max_loc, max_val


def num_bits_needed(num_leds):
    return max(1, math.ceil(math.log2(max(num_leds, 2))))


def decode_index(bits):
    """bits: list of 0/1, most-significant bit first -> integer."""
    value = 0
    for b in bits:
        value = (value << 1) | b
    return value


def decode_blobs(blobs, bit_planes, brightness_threshold, num_leds):
    """Given detected blob positions and one captured frame per bit plane,
    decode each blob's LED index and return the same point-list shape the
    capture scripts write out.

    bit_planes: list of frames (or None for a failed capture), MSB-first
                is NOT assumed here - caller decides bit order and must
                keep it consistent between capture and decode.
    """
    points = [
        {"index": i, "x": None, "y": None, "found": False, "brightness": 0.0}
        for i in range(num_leds)
    ]
    seen_indices = set()
    for (bx, by) in blobs:
        bits = []
        for bit_frame in bit_planes:
            if bit_frame is None:
                bits.append(0)
                continue
            brightness = sample_brightness(bit_frame, bx, by)
            bits.append(1 if brightness >= brightness_threshold else 0)
        index = decode_index(bits)
        if index >= num_leds:
            print(f"Blob at ({bx:.0f},{by:.0f}) decoded to out-of-range index {index} - skipping")
            continue
        if index in seen_indices:
            print(f"Blob at ({bx:.0f},{by:.0f}) decoded to index {index}, already assigned - skipping")
            continue
        seen_indices.add(index)
        points[index] = {
            "index": index,
            "x": int(bx),
            "y": int(by),
            "found": True,
            "brightness": 255.0,
        }
    return points
