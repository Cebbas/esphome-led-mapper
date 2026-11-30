"""Websocket commands used by the LED Mapper sidebar panel."""
from __future__ import annotations

import json
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import mapping
from .const import DOMAIN

_ENTRY = {vol.Required("entry_id"): str}
_OUTPUT = {
    vol.Required("width"): vol.All(int, vol.Range(min=1, max=512)),
    vol.Required("height"): vol.All(int, vol.Range(min=1, max=512)),
    vol.Optional("auto_center", default=False): bool,
}


def _get(hass: HomeAssistant, connection, msg) -> dict[str, Any] | None:
    data = hass.data.get(DOMAIN, {}).get("entries", {}).get(msg["entry_id"])
    if data is None:
        connection.send_error(msg["id"], "not_found", "Unknown LED Mapper entry")
    return data


def _sorted_views(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"angle": float(angle), "mapping": m}
        for angle, m in sorted(data["views"].items(), key=lambda kv: float(kv[0]))
    ]


def _check_views(views: list[dict[str, Any]]) -> None:
    if not views:
        raise HomeAssistantError("No saved views yet - map at least one view first.")
    sizes = {(v["mapping"]["frame_width"], v["mapping"]["frame_height"]) for v in views}
    if len(sizes) > 1:
        raise HomeAssistantError(
            "Views were captured at different camera resolutions - redo them with the same camera."
        )


def _preview_points(views: list[dict[str, Any]], auto_center: bool) -> list[dict[str, Any]]:
    _check_views(views)
    views, _rejected = mapping.clean_views(views)
    if len(views) == 1:
        return mapping.single_view_points(views[0]["mapping"])
    return mapping.combine_views(views, auto_center)


def _output(views, kind: str, width: int, height: int, auto_center: bool) -> dict[str, str]:
    _check_views(views)
    views, _rejected = mapping.clean_views(views)
    if kind == "mapping_3d":
        pts = _preview_points(views, auto_center)
        return {"filename": "mapping_3d.json", "note": "x/y/z per LED in camera pixels.",
                "text": json.dumps({"led_count": len(pts), "points": pts}, indent=2)}
    raw = mapping.raw_2d_mapping(views, auto_center)
    if kind == "raw_2d":
        return {"filename": "mapping_2d.json", "note": "Raw 2D mapping.",
                "text": json.dumps(raw, indent=2)}
    if kind == "wled_ledmap":
        ledmap, collisions = mapping.build_ledmap(raw, width, height)
        note = (f"Upload as {mapping.LEDMAP_FILENAME}. "
                f"{sum(1 for v in ledmap if v != -1)}/{raw['led_count']} LEDs placed in a "
                f"{width}x{height} grid.")
        if collisions:
            note += f" {collisions} LEDs shared a cell and are unmapped - try a larger grid."
        return {"filename": mapping.LEDMAP_FILENAME, "note": note,
                "text": mapping.ledmap_json(ledmap, width, height)}
    if kind == "wled_height_ledmap":
        order = mapping.height_ledmap(raw)
        return {"filename": mapping.LEDMAP_FILENAME,
                "note": "1D ledmap ordered by height (bottom first). Leave WLED in "
                        "1D mode; effects then travel up the tree.",
                "text": mapping.ledmap_json(order)}
    if kind == "esphome_pixel_mapper":
        text, collisions = mapping.render_pixel_mapper(raw, width, height)
        note = f"Paste into addressable_light display (width {width}, height {height})."
        if collisions:
            note += f" {collisions} grid collisions - try a larger grid."
        return {"filename": "pixel_mapper.txt", "note": note, "text": text}
    raise HomeAssistantError(f"Unknown output kind {kind}")


def async_register_websocket_commands(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_devices)
    websocket_api.async_register_command(hass, ws_prepare)
    websocket_api.async_register_command(hass, ws_set_leds)
    websocket_api.async_register_command(hass, ws_finish)
    websocket_api.async_register_command(hass, ws_save_view)
    websocket_api.async_register_command(hass, ws_views)
    websocket_api.async_register_command(hass, ws_delete_view)
    websocket_api.async_register_command(hass, ws_preview)
    websocket_api.async_register_command(hass, ws_output)
    websocket_api.async_register_command(hass, ws_install_ledmap)
    websocket_api.async_register_command(hass, ws_suggest_grid)


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "led_mapper/devices"})
@websocket_api.async_response
async def ws_devices(hass, connection, msg):
    entries = hass.data.get(DOMAIN, {}).get("entries", {})
    connection.send_result(msg["id"], [
        {"entry_id": eid, "title": d["entry"].title, "num_leds": d["backend"].num_leds}
        for eid, d in entries.items()
    ])


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "led_mapper/prepare", **_ENTRY})
@websocket_api.async_response
async def ws_prepare(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    try:
        await data["backend"].async_prepare()
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "backend_error", str(err))
        return
    connection.send_result(msg["id"], {"num_leds": data["backend"].num_leds})


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "led_mapper/set_leds", **_ENTRY,
    vol.Required("on"): [vol.All(int, vol.Range(min=0))],
})
@websocket_api.async_response
async def ws_set_leds(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    try:
        await data["backend"].async_set_leds(msg["on"])
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "backend_error", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "led_mapper/finish", **_ENTRY})
@websocket_api.async_response
async def ws_finish(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    try:
        await data["backend"].async_finish()
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "backend_error", str(err))
        return
    connection.send_result(msg["id"])


async def _save(data: dict[str, Any]) -> None:
    await data["store"].async_save({"views": data["views"]})


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "led_mapper/save_view", **_ENTRY,
    vol.Required("angle"): vol.Coerce(float),
    vol.Required("mapping"): dict,
})
@websocket_api.async_response
async def ws_save_view(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    m = msg["mapping"]
    try:
        if m["led_count"] != data["backend"].num_leds:
            raise ValueError("led_count does not match the configured number of LEDs")
        int(m["frame_width"]), int(m["frame_height"]), list(m["points"])
    except (KeyError, TypeError, ValueError) as err:
        connection.send_error(msg["id"], "invalid_mapping", str(err))
        return
    data["views"][str(msg["angle"])] = m
    await _save(data)
    connection.send_result(msg["id"])


def _view_summaries(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"angle": v["angle"],
         "found": sum(1 for p in v["mapping"]["points"] if p.get("found")),
         "total": v["mapping"]["led_count"]}
        for v in _sorted_views(data)
    ]


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "led_mapper/views", **_ENTRY})
@websocket_api.async_response
async def ws_views(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    connection.send_result(msg["id"], _view_summaries(data))


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "led_mapper/delete_view", **_ENTRY,
    vol.Required("angle"): vol.Coerce(float),
})
@websocket_api.async_response
async def ws_delete_view(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    data["views"].pop(str(msg["angle"]), None)
    await _save(data)
    connection.send_result(msg["id"], _view_summaries(data))


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "led_mapper/preview", **_ENTRY,
    vol.Optional("auto_center", default=False): bool,
})
@websocket_api.async_response
async def ws_preview(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    try:
        views = _sorted_views(data)
        _check_views(views)
        _cleaned, rejected = mapping.clean_views(views)
        pts = _preview_points(views, msg["auto_center"])
    except (HomeAssistantError, ValueError) as err:
        connection.send_error(msg["id"], "preview_failed", str(err))
        return
    kinds = [p.get("kind", "missing") for p in pts]
    summary = (f"{sum(1 for k in kinds if k != 'missing')}/{len(pts)} LEDs placed: "
               f"{kinds.count('measured')} measured, "
               f"{kinds.count('depth_estimated')} depth-estimated, "
               f"{kinds.count('interpolated')} interpolated")
    if rejected:
        summary += f"; {rejected} suspicious detections dropped"
    connection.send_result(msg["id"], {"points": pts, "summary": summary})


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "led_mapper/output", **_ENTRY, **_OUTPUT,
    vol.Required("kind"): vol.In(["wled_ledmap", "wled_height_ledmap", "esphome_pixel_mapper", "raw_2d", "mapping_3d"]),
})
@websocket_api.async_response
async def ws_output(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    try:
        result = _output(_sorted_views(data), msg["kind"], msg["width"], msg["height"],
                         msg["auto_center"])
    except (HomeAssistantError, ValueError) as err:
        connection.send_error(msg["id"], "output_failed", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "led_mapper/install_ledmap", **_ENTRY, **_OUTPUT,
    vol.Optional("kind", default="wled_ledmap"): vol.In(["wled_ledmap", "wled_height_ledmap"]),
})
@websocket_api.async_response
async def ws_install_ledmap(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    try:
        result = _output(_sorted_views(data), msg["kind"], msg["width"], msg["height"],
                         msg["auto_center"])
        message = await data["backend"].async_install_ledmap(result["text"])
    except (HomeAssistantError, ValueError) as err:
        connection.send_error(msg["id"], "install_failed", str(err))
        return
    connection.send_result(msg["id"], {"message": message, "note": result["note"]})


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "led_mapper/suggest_grid", **_ENTRY,
    vol.Optional("auto_center", default=False): bool,
    vol.Optional("fill", default=0.55): vol.All(vol.Coerce(float), vol.Range(min=0.2, max=0.95)),
})
@websocket_api.async_response
async def ws_suggest_grid(hass, connection, msg):
    if (data := _get(hass, connection, msg)) is None:
        return
    try:
        views = _sorted_views(data)
        _check_views(views)
        views, _rejected = mapping.clean_views(views)
        raw = mapping.raw_2d_mapping(views, msg["auto_center"])
        result = mapping.suggest_grid(raw, msg["fill"])
    except (HomeAssistantError, ValueError) as err:
        connection.send_error(msg["id"], "suggest_failed", str(err))
        return
    connection.send_result(msg["id"], result)
