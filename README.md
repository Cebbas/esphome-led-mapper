# esphome-led-mapper

Camera-based 2D/3D position mapping for individually addressable LEDs
(WS2812B etc.) — the same idea as Twinkly's app-based mapping, but DIY and
open. Two backends, same raw mapping format:

- **[ESPHome](https://esphome.io)** — a custom native-API config, output
  feeds an ESPHome `addressable_light` display's `pixel_mapper` lambda.
- **[WLED](https://kno.wled.ge)** — stock firmware, driven entirely over
  its existing JSON API, output is a WLED `ledmap1.json`.

Pick whichever you already run; see `wled/README.md` for the WLED-specific
steps. The rest of this README covers the ESPHome backend.

## Home Assistant integration (HACS)

The repo is also a HACS custom integration (`custom_components/led_mapper`)
that adds a **LED Mapper** page to the Home Assistant sidebar. Open it on
your phone, point the camera at the lights and it does everything the
scripts do - no computer, no OpenCV (the image analysis runs in the
browser).

1. HACS -> Custom repositories -> add this repo as an *Integration*, install,
   restart Home Assistant. (The repo is private, which HACS cannot read by
   itself - make it public, or use a helper such as "Private Integrations".)
2. Settings -> Devices & services -> Add integration -> **LED Mapper**, pick
   WLED (host, segment) or ESPHome (device name, LED count). ESPHome nodes
   must be flashed from `esphome/led-mapper-example.yaml`, which provides the
   services the integration calls.
3. Open **LED Mapper** in the sidebar, start the camera, press *Test
   detection* to check the threshold (spots found vs LEDs), map the view,
   check the picture, save it. For a tree repeat from 4 sides, then press
   *Show 3D preview*. Colours: blue-to-green = measured, red = depth
   estimated from one side only, white = interpolated between neighbours.
   Detections far from their wiring neighbours (reflections, stray lights)
   are dropped before mapping, and short gaps are filled by interpolation.
4. Press *Suggest grid size*, then generate a WLED `ledmap1.json` (or *Install ledmap on WLED* to upload it),
   or an ESPHome `pixel_mapper`.

The browser only allows camera access on **HTTPS** pages (Nabu Casa, a
reverse proxy) or in the companion app with camera permission granted. Mapped
views are stored in Home Assistant, so they survive restarts.

Status: written without a Home Assistant test instance - the mapping maths
and the browser image analysis are tested against simulated data, the
Home Assistant glue (config flow, websocket commands, panel registration)
is not. Expect to report a bug or two.

## How it works

1. The ESP device runs an ESPHome config exposing a **custom native API
   service** (`set_single_pixel`) that lights exactly one LED at a time at
   full white, and a `clear_all` service to blank the strip. (The WLED
   backend does the equivalent over WLED's own JSON API instead — no
   firmware config needed there.)
2. A Python script (`mapper/capture_map.py`, or `capture_map_wled.py` for
   WLED) connects to the device, steps through every LED index, and for
   each one:
   - clears the strip
   - lights just that LED
   - grabs a frame from a webcam/video
   - finds the brightest blob in the frame → (x, y) pixel coordinate
3. The result is saved as `mappings/<name>.json`: a list of
   `{index, x, y, found}` for every LED. Both capture scripts write this
   same format, so either one can feed either generator below.
4. `mapper/generate_pixel_mapper.py` (ESPHome) or
   `mapper/generate_wled_ledmap.py` (WLED) turn that raw mapping into a
   normalized grid (`width` × `height`) and:
   - **ESPHome**: a C++ snippet for an
     [`addressable_light` display](https://esphome.io/components/display/addressable_light)'s
     `pixel_mapper` lambda, so you can run arbitrary 2D/3D-aware effects
     (snowfall, plasma, comet, sound-reactive) using real physical LED
     positions instead of wiring order.
   - **WLED**: a `ledmap1.json` so WLED's built-in 2D effects address
     pixels by physical position instead of wiring order.

## Status

First working version. **Not yet tested against real hardware/camera** —
treat the capture script as a solid starting point, not a finished,
battle-tested tool. Known rough edges are listed under "Next steps" below.

## Repo layout

```
esphome/
  led-mapper-example.yaml    # ESPHome config: strip + mapping API services
  secrets.yaml.example       # template for secrets.yaml (wifi, API key, OTA)
wled/
  README.md                  # WLED-specific setup + usage (no firmware config needed)
custom_components/led_mapper/   # HACS integration: sidebar panel, config flow, mapping logic
hacs.json
mapper/
  requirements.txt
  structured_light.py        # shared binary/Gray-code blob detection + decode logic
  capture_map_fast.py         # ESPHome, fast: O(log N) captures via structured light
  capture_map.py              # ESPHome, slow: one capture per LED (fallback)
  capture_map_wled_fast.py     # WLED, fast: same idea over WLED's JSON API
  capture_map_wled.py          # WLED, slow: one capture per LED (fallback)
  visualize_mapping.py        # draw the mapping on its reference photo to sanity-check it
  combine_views.py            # several camera angles -> 3D mapping + unwrapped 2D mapping
  visualize_3d.py             # 3D mapping -> drag-to-rotate HTML preview
  generate_pixel_mapper.py    # raw mapping -> ESPHome pixel_mapper lambda + grid
  generate_wled_ledmap.py     # raw mapping -> WLED ledmap1.json
mappings/
  .gitkeep                   # captured mapping JSON files land here
```

## Hardware assumptions

- ESP32 (adjust `esphome/led-mapper-example.yaml` for ESP8266 if needed)
- WS2812B (or compatible) addressable strip
- A webcam or phone casting video to the computer running the capture script
- Dim/dark room during mapping (same requirement as Twinkly/xLights-style
  camera mapping — ambient light confuses the brightest-pixel detection)

## Setup

### 1. Flash the ESP device

```bash
cd esphome
cp secrets.yaml.example secrets.yaml   # fill in wifi + a generated encryption key
esphome run led-mapper-example.yaml
```

Edit `substitutions.led_pin` / `substitutions.num_leds` (and `chipset` /
`rgb_order` on the `light:` entry) to match your actual strip before
flashing.

### 2. Capture the mapping

**Recommended: the fast method.** `capture_map_fast.py` uses binary
structured light to find every LED's position in `ceil(log2(num_leds)) + 1`
camera captures instead of one capture per LED - for 150 LEDs, about 9
frames instead of 150, so mapping takes seconds instead of minutes:

```bash
cd mapper
pip install -r requirements.txt
python capture_map_fast.py --host led-mapper.local \
    --encryption-key "<api_key from secrets.yaml>" \
    --num-leds 150 --camera 0 --output ../mappings/tree.json
```

This needs LEDs spaced out enough that the camera can see several lit at
once as *separate* blobs (see `structured_light.py` for how it works).
Any individual LED it still can't decode is automatically retried
one-at-a-time afterwards (pass `--no-retry-missing` to turn that off), so
in practice the two methods combine rather than being an either/or. If
most/all of your LEDs are packed too densely for separate blobs in the
first place, go straight to the original one-at-a-time `capture_map.py`
instead, same arguments:

```bash
python capture_map.py --host led-mapper.local \
    --encryption-key "<api_key from secrets.yaml>" \
    --num-leds 150 --camera 0 --output ../mappings/tree.json
```

Either way, use `--camera <path-to-video-file>` instead of `--camera 0` to
map from a pre-recorded video (e.g. if you'd rather record once and tune
detection settings afterwards without re-running the capture).

### 3. Check the result

Every capture script also saves an all-LEDs-lit reference photo next to
the mapping JSON (`<name>_reference.jpg`). Plot the detected positions on
top of it to eyeball whether the mapping is actually right, the same kind
of preview Twinkly's app shows you after mapping:

```bash
python visualize_mapping.py ../mappings/tree.json \
    --background ../mappings/tree_reference.jpg
```

Writes `tree_preview.png`: a green numbered dot per detected LED, thin
lines joining consecutive wiring-order LEDs (so a cable run that loops
back oddly is obvious at a glance), and a summary of anything still
missing. Add `--show` to also pop up a window instead of only saving the
file.

### 4. Generate the ESPHome pixel_mapper

```bash
python generate_pixel_mapper.py ../mappings/tree.json --width 16 --height 16
```

This prints a `pixel_mapper` lambda and the matching `width`/`height` to
paste into an `addressable_light` display block, plus (with `--output`) the
same grid as JSON for use in your own custom effects.

## Mapping all the way around a tree (3D)

A single camera view can't see the back of a tree. Instead, capture from
several sides and combine them. Leave the tree and strip alone and move
only the camera, in a circle around it: same height, same distance, same
zoom, aimed at the middle of the tree (stand far back and zoom in a bit -
the math assumes a flat, non-perspective view). Run any capture script
once per position, always walking the same direction:

```bash
python capture_map_wled_fast.py --host wled-tree.local --num-leds 150 \
    --camera 0 --output ../mappings/tree_0.json      # front
# ...move the camera a quarter turn, then 90, 180, 270
python combine_views.py \
    --view 0=../mappings/tree_0.json   --view 90=../mappings/tree_90.json \
    --view 180=../mappings/tree_180.json --view 270=../mappings/tree_270.json \
    --output ../mappings/tree_3d.json
python visualize_3d.py ../mappings/tree_3d.json     # open the HTML, drag to rotate
```

Two outputs come out of `combine_views.py`:

- `tree_3d.json` - x/y/z per LED (pixels, origin on the tree's axis), with
  which views saw each LED. LEDs seen from two non-opposite views are
  solved exactly; LEDs seen from only one are placed on the camera-facing
  side using the tree radius at that height (shown in red in the 3D
  preview when you tick "highlight depth-estimated" - check those first).
- `tree_3d_unwrapped.json` - the same LEDs as an ordinary 2D mapping where
  x is the angle around the tree and y is height, so
  `generate_wled_ledmap.py` / `generate_pixel_mapper.py` work on it
  unchanged. Effects then run around the tree and up/down it. The seam
  (left/right edge of the grid) is the direction of the first view.

Two views (e.g. 0 and 90) work but leave more LEDs depth-estimated and can
miss LEDs hidden from both; 4 views is a good default, more is better.
`--auto-center` can help if the tree isn't centred in the frame.

## WLED backend

If you'd rather use stock WLED firmware instead of ESPHome, see
`wled/README.md` — same capture-and-generate flow, driven entirely over
WLED's JSON API (`capture_map_wled.py` + `generate_wled_ledmap.py`), no
firmware config required.

## Next steps / known gaps

- [ ] Validate blob/brightness detection against a real strip + room;
      may need exposure/threshold tuning for noisy sensors
- [ ] Ambient-light robustness for the fast method: capture each bit
      plane's complement too and compare brightness *differences* rather
      than an absolute threshold (standard Gray-code structured-light
      practice) - more reliable under imperfect darkness
- [ ] Perspective-correct 3D (current multi-view combine assumes a far-away,
      zoomed camera at the same height/distance for every angle)
- [ ] Optional: auto-discover the device via mDNS instead of passing `--host`
- [ ] Optional: live preview window showing detected point per LED for
      manual correction of misses
- [ ] Package as an ESPHome `external_component` so the API services ship
      as a reusable component instead of hand-written YAML

## Background / prior art

- ESPHome's `addressable_light` display platform already supports a
  `pixel_mapper` lambda for arbitrary (non-grid) LED layouts — this project
  exists to *generate* that lambda from a real camera capture instead of
  writing coordinates by hand.
- [`yaacoo/MappedNeopixelAnimatedLight`](https://github.com/yaacoo/MappedNeopixelAnimatedLight) —
  similar blink + video-analysis approach for plain Arduino/ESP8266,
  2D only.
- [`aaknitt/pixel_mapper`](https://github.com/aaknitt/pixel_mapper) — 3D
  version using three camera angles, targets xLights/E1.31 rather than
  ESPHome.
