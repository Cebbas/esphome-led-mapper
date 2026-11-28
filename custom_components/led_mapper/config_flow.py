"""Config flow: one entry per WLED segment / ESPHome strip to map."""
from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    BACKEND_ESPHOME,
    BACKEND_WLED,
    CONF_BACKEND,
    CONF_ESPHOME_NODE,
    CONF_HOST,
    CONF_NUM_LEDS,
    CONF_SEGMENT,
    DOMAIN,
)


class LedMapperConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=[BACKEND_WLED, BACKEND_ESPHOME])

    async def async_step_wled(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            num_leds = user_input.get(CONF_NUM_LEDS) or 0
            try:
                session = async_get_clientsession(self.hass)
                async with session.get(
                    f"http://{host}/json/info", timeout=aiohttp.ClientTimeout(total=5)
                ) as resp:
                    resp.raise_for_status()
                    info = await resp.json()
                if not num_leds:
                    num_leds = int(info.get("leds", {}).get("count", 0))
                if num_leds <= 0:
                    errors[CONF_NUM_LEDS] = "no_leds"
            except (aiohttp.ClientError, TimeoutError, ValueError):
                errors["base"] = "cannot_connect"
            if not errors:
                segment = user_input[CONF_SEGMENT]
                await self.async_set_unique_id(f"wled-{host}-{segment}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"WLED {host} (segment {segment})",
                    data={CONF_BACKEND: BACKEND_WLED, CONF_HOST: host,
                          CONF_SEGMENT: segment, CONF_NUM_LEDS: num_leds},
                )
        return self.async_show_form(
            step_id="wled",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_SEGMENT, default=0): vol.Coerce(int),
                vol.Optional(CONF_NUM_LEDS, default=0): vol.Coerce(int),
            }),
            errors=errors,
        )

    async def async_step_esphome(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            node = user_input[CONF_ESPHOME_NODE].strip().replace("-", "_")
            if not self.hass.services.has_service("esphome", f"{node}_set_single_pixel"):
                errors["base"] = "service_not_found"
            elif user_input[CONF_NUM_LEDS] <= 0:
                errors[CONF_NUM_LEDS] = "no_leds"
            if not errors:
                await self.async_set_unique_id(f"esphome-{node}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"ESPHome {node}",
                    data={CONF_BACKEND: BACKEND_ESPHOME, CONF_ESPHOME_NODE: node,
                          CONF_NUM_LEDS: user_input[CONF_NUM_LEDS]},
                )
        return self.async_show_form(
            step_id="esphome",
            data_schema=vol.Schema({
                vol.Required(CONF_ESPHOME_NODE): str,
                vol.Required(CONF_NUM_LEDS): vol.Coerce(int),
            }),
            errors=errors,
        )
