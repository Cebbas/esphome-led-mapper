# WLED backend

Unlike the ESPHome backend, there's no firmware config to write here — you
flash the stock [WLED](https://kno.wled.ge) firmware as usual and the
mapping tools below drive it entirely over its existing JSON API.

## 1. Set up the device in WLED's own UI

In the WLED web UI:

1. **Config → LED Preferences** — set your LED count, data GPIO pin, and
   color order for the strip.
2. Make sure **Segment 0** spans the whole strip (0 to LED count). The
   capture script addresses LEDs through this segment by default
   (`--segment-id 0`); change it if you use a different segment.
3. Nothing else to enable — the JSON API (`/json/state`) is on by default.

## 2. Capture the mapping

Same idea as the ESPHome version: light one LED at a time, photograph it,
find the brightest point.

```bash
cd mapper
pip install -r requirements.txt
python capture_map_wled.py --host wled-tree.local \
    --num-leds 150 --camera 0 --output ../mappings/tree.json
```

This uses the same raw mapping JSON format as the ESPHome capture script,
so either one can feed into either generator below.

Run it in a dim/dark room — ambient light confuses brightest-pixel
detection.

## 3. Generate a WLED `ledmap.json`

WLED's built-in 2D effects assume pixels are wired in row-major order
(`index = y * width + x`). A `ledmap.json` remaps your strip's actual
wiring order into that logical order — see the
[WLED mapping wiki](https://github.com/Aircoookie/WLED/wiki/Mapping).

```bash
python generate_wled_ledmap.py ../mappings/tree.json --width 16 --height 16 \
    --output ledmap.json
```

LEDs that weren't detected during capture are mapped to `-1` (WLED treats
that as "no physical pixel here" rather than lighting whatever happens to
be wired to that matrix cell).

## 4. Install the ledmap and enable the matrix

1. Open `http://<device-ip>/edit`, upload `ledmap.json` to the device's
   filesystem root.
2. **Config → LED Preferences** → under your segment, set **Width** and
   **Height** to the same values you passed to `generate_wled_ledmap.py`,
   and turn the segment into a 2D matrix.
3. Reboot if prompted. WLED's 2D effects (and `usermod`/custom effects
   using the matrix API) should now line up with the physical layout
   instead of wiring order.

## Caveats

- Capture briefly forces the segment to a solid black effect and overrides
  individual pixels via the JSON API's `i` field — don't run it while the
  strip is doing something else you care about.
- Only one camera angle / 2D mapping is implemented; there's no WLED-side
  equivalent of 3D mapping here yet.
