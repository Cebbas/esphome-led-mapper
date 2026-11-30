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

**Recommended: the fast method.** `capture_map_wled_fast.py` finds every
LED's position in `ceil(log2(num_leds)) + 1` camera captures (binary
structured light - see `../mapper/structured_light.py`) instead of one
capture per LED, so mapping takes seconds instead of minutes:

```bash
cd mapper
pip install -r requirements.txt
python capture_map_wled_fast.py --host wled-tree.local \
    --num-leds 150 --camera 0 --output ../mappings/tree.json
```

This needs LEDs spaced out enough that the camera sees several lit at
once as separate blobs. Any individual LED it still can't decode is
automatically retried one-at-a-time afterwards (pass `--no-retry-missing`
to turn that off), so in practice the two methods combine rather than
being an either/or. If most/all of your LEDs are packed too densely for
separate blobs in the first place, go straight to the original
one-LED-at-a-time version instead, same arguments:

```bash
python capture_map_wled.py --host wled-tree.local \
    --num-leds 150 --camera 0 --output ../mappings/tree.json
```

Both write the same raw mapping JSON format as the ESPHome capture
scripts, so any of the four can feed either generator.

Run either in a dim/dark room — ambient light confuses brightness-based
detection.

## 3. Check the result

Every capture script also saves an all-LEDs-lit reference photo next to
the mapping JSON (`<name>_reference.jpg`). Plot the detected positions on
top of it to eyeball whether the mapping is actually right:

```bash
python visualize_mapping.py ../mappings/tree.json \
    --background ../mappings/tree_reference.jpg
```

Writes `tree_preview.png` with a numbered dot per detected LED and a
summary of anything still missing.

## 4. Generate a WLED `ledmap1.json`

WLED's built-in 2D effects address pixels in row-major order
(`cell = y * width + x`). The ledmap has one entry per grid cell in that
order, and each entry is the physical LED (wiring index) that sits in that
cell, or `-1` where there is none — see the
[WLED mapping docs](https://kno.wled.ge/advanced/mapping/). The file also
carries `width` and `height`, so WLED sets the matrix size itself.

```bash
python generate_wled_ledmap.py ../mappings/tree.json --width 16 --height 16 \
    --output ledmap1.json
```

LEDs that weren't detected during capture simply don't appear in the map,
and cells without an LED are `-1`. If two LEDs land in the same cell the
second one is left out and a warning is printed: use a larger grid. For a
tree, roughly half of the cells in use (fill 0.5–0.6) is a good balance
between resolution and matrix size; the Home Assistant panel has a
*Suggest grid size* button that finds such a size for you.

## 5. Install the ledmap and enable the matrix

1. Open `http://<device-ip>/edit`, upload `ledmap1.json` to the device's
   filesystem root. WLED loads `ledmapN.json` as map N, so use a numbered
   name: field reports say a plain `ledmap.json` can misbehave. Reboot
   WLED so the new map shows up.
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
