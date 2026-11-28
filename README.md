# esphome-led-mapper

Camera-based 2D/3D position mapping for individually addressable LEDs
(WS2812B etc.) controlled by [ESPHome](https://esphome.io) — the same idea
as Twinkly's app-based mapping, but DIY and open.

## How it works

1. The ESP device runs an ESPHome config exposing a **custom native API
   service** (`set_single_pixel`) that lights exactly one LED at a time at
   full white, and a `clear_all` service to blank the strip.
2. A Python script (`mapper/capture_map.py`) connects to the device over
   the ESPHome native API, steps through every LED index, and for each one:
   - clears the strip
   - lights just that LED
   - grabs a frame from a webcam/video
   - finds the brightest blob in the frame → (x, y) pixel coordinate
3. The result is saved as `mappings/<name>.json`: a list of
   `{index, x, y, found}` for every LED.
4. `mapper/generate_pixel_mapper.py` turns that raw mapping into:
   - a normalized grid size (`width` × `height`)
   - a C++ snippet you can drop straight into an ESPHome
     [`addressable_light` display](https://esphome.io/components/display/addressable_light)
     as a `pixel_mapper` lambda, so you can run arbitrary 2D/3D-aware
     effects (snowfall, plasma, comet, sound-reactive) using real
     physical LED positions instead of wiring order.

## Status

First working version. **Not yet tested against real hardware/camera** —
treat the capture script as a solid starting point, not a finished,
battle-tested tool. Known rough edges are listed under "Next steps" below.

## Repo layout

```
esphome/
  led-mapper-example.yaml   # ESPHome config: strip + mapping API services
  secrets.yaml.example      # template for secrets.yaml (wifi, API key, OTA)
mapper/
  requirements.txt
  capture_map.py            # steps through LEDs, captures frames, builds raw mapping
  generate_pixel_mapper.py  # raw mapping -> ESPHome pixel_mapper lambda + grid
mappings/
  .gitkeep                  # captured mapping JSON files land here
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

```bash
cd mapper
pip install -r requirements.txt
python capture_map.py --host led-mapper.local \
    --encryption-key "<api_key from secrets.yaml>" \
    --num-leds 150 --camera 0 --output ../mappings/tree.json
```

Use `--camera <path-to-video-file>` instead of `--camera 0` to map from a
pre-recorded video (e.g. if you'd rather record once and tune detection
settings afterwards without re-blinking the strip).

### 3. Generate the ESPHome pixel_mapper

```bash
python generate_pixel_mapper.py ../mappings/tree.json --width 16 --height 16
```

This prints a `pixel_mapper` lambda and the matching `width`/`height` to
paste into an `addressable_light` display block, plus (with `--output`) the
same grid as JSON for use in your own custom effects.

## Next steps / known gaps

- [ ] Validate brightest-pixel detection against a real strip + room;
      may need exposure/threshold tuning or a dedicated "find blob"
      algorithm (contour centroid vs. simple max-pixel) for noisy sensors
- [ ] 3D mapping (multiple camera angles, like `aaknitt/pixel_mapper`) —
      current version is 2D-only (single camera view)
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
