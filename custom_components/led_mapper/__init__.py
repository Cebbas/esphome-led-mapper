"""LED Mapper: camera-based position mapping for WLED / ESPHome strips."""
from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .backend import EsphomeBackend, WledBackend
from .const import (
    BACKEND_WLED,
    CONF_BACKEND,
    CONF_ESPHOME_NODE,
    CONF_HOST,
    CONF_NUM_LEDS,
    CONF_SEGMENT,
    DOMAIN,
    PANEL_URL_PATH,
    STATIC_URL,
    STORAGE_VERSION,
)
from .ws_api import async_register_websocket_commands

_LOGGER = logging.getLogger(__name__)
_FRONTEND_DIR = Path(__file__).parent / "frontend"
_VERSION = "0.2.0"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    domain_data = hass.data.setdefault(DOMAIN, {"entries": {}, "panel": False})

    if entry.data[CONF_BACKEND] == BACKEND_WLED:
        backend = WledBackend(hass, entry.data[CONF_HOST], entry.data[CONF_SEGMENT],
                              entry.data[CONF_NUM_LEDS])
    else:
        backend = EsphomeBackend(hass, entry.data[CONF_ESPHOME_NODE], entry.data[CONF_NUM_LEDS])

    store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
    saved = await store.async_load() or {}
    domain_data["entries"][entry.entry_id] = {
        "entry": entry,
        "backend": backend,
        "store": store,
        "views": saved.get("views", {}),
    }

    if not domain_data["panel"]:
        async_register_websocket_commands(hass)
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(_FRONTEND_DIR), False)]
        )
        await panel_custom.async_register_panel(
            hass,
            webcomponent_name="led-mapper-panel",
            frontend_url_path=PANEL_URL_PATH,
            module_url=f"{STATIC_URL}/led-mapper-panel.js?v={_VERSION}",
            sidebar_title="LED Mapper",
            sidebar_icon="mdi:lightbulb-group-outline",
            require_admin=True,
            config={},
        )
        domain_data["panel"] = True
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    domain_data = hass.data.get(DOMAIN)
    if not domain_data:
        return True
    domain_data["entries"].pop(entry.entry_id, None)
    if not domain_data["entries"] and domain_data["panel"]:
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
        domain_data["panel"] = False
    return True
