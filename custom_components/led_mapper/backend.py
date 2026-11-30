"""LED backends: WLED over its JSON API, ESPHome through its HA services."""
from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .mapping import LEDMAP_FILENAME, LEDMAP_SLOT

_LOGGER = logging.getLogger(__name__)
_TIMEOUT = aiohttp.ClientTimeout(total=8)


class LedBackend(ABC):
    """Light exactly the LEDs asked for and nothing else."""

    num_leds: int

    @abstractmethod
    async def async_prepare(self) -> None:
        """Get the strip ready: all LEDs black, effects out of the way."""

    @abstractmethod
    async def async_set_leds(self, on: list[int]) -> None:
        """Light these LED indices white, everything else black."""

    @abstractmethod
    async def async_finish(self) -> None:
        """Blank the strip and hand control back."""

    async def async_install_ledmap(self, ledmap_text: str) -> str:
        raise HomeAssistantError("Installing a ledmap is only supported for WLED")


class WledBackend(LedBackend):
    def __init__(self, hass: HomeAssistant, host: str, segment_id: int, num_leds: int) -> None:
        self._session = async_get_clientsession(hass)
        self._host = host
        self._seg = segment_id
        self.num_leds = num_leds
        self._saved: dict[str, Any] | None = None

    async def _post(self, payload: dict[str, Any]) -> None:
        try:
            async with self._session.post(
                f"http://{self._host}/json/state", json=payload, timeout=_TIMEOUT
            ) as resp:
                resp.raise_for_status()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(f"WLED at {self._host} not reachable: {err}") from err

    async def _get_state(self) -> dict[str, Any]:
        async with self._session.get(
            f"http://{self._host}/json/state", timeout=_TIMEOUT
        ) as resp:
            resp.raise_for_status()
            return await resp.json()

    async def async_prepare(self) -> None:
        try:
            state = await self._get_state()
            seg = next((s for s in state.get("seg", []) if s.get("id") == self._seg), {})
            self._saved = {
                "on": state.get("on", True),
                "bri": state.get("bri", 128),
                "seg": {k: seg[k] for k in ("fx", "sx", "ix", "pal", "col") if k in seg},
            }
        except (aiohttp.ClientError, TimeoutError, ValueError):
            self._saved = None
        # Effects redraw every pixel each frame and would wipe individually
        # set pixels, so switch to solid black and freeze the segment.
        await self._post({"on": True, "bri": 255, "transition": 0,
                          "seg": [{"id": self._seg, "frz": False, "fx": 0,
                                   "col": [[0, 0, 0]]}]})
        await self._post({"seg": [{"id": self._seg, "frz": True}]})
        await self.async_set_leds([])

    async def async_set_leds(self, on: list[int]) -> None:
        i_array: list[Any] = [0, self.num_leds, [0, 0, 0]]
        for idx in on:
            i_array.extend([idx, [255, 255, 255]])
        await self._post({"seg": [{"id": self._seg, "i": i_array}]})

    async def async_finish(self) -> None:
        await self.async_set_leds([])
        await self._post({"seg": [{"id": self._seg, "frz": False}]})
        if self._saved:
            seg = {"id": self._seg, **self._saved["seg"]}
            await self._post({"on": self._saved["on"], "bri": self._saved["bri"],
                              "seg": [seg]})
            self._saved = None

    async def async_install_ledmap(self, ledmap_text: str) -> str:
        form = aiohttp.FormData()
        form.add_field("data", ledmap_text.encode(), filename=LEDMAP_FILENAME,
                       content_type="application/json")
        try:
            async with self._session.post(
                f"http://{self._host}/upload", data=form, timeout=_TIMEOUT
            ) as resp:
                resp.raise_for_status()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(f"Upload to WLED failed: {err}") from err
        try:
            await self._post({"ledmap": LEDMAP_SLOT})
            return (f"Uploaded {LEDMAP_FILENAME} and selected map {LEDMAP_SLOT}. "
                    "If effects look wrong, reboot WLED and select the map in "
                    "its 2D settings.")
        except HomeAssistantError:
            return f"Uploaded {LEDMAP_FILENAME}. Reboot WLED to load it."


class EsphomeBackend(LedBackend):
    """Drives the set_single_pixel / clear_all services from
    esphome/led-mapper-example.yaml, which the ESPHome integration exposes
    as Home Assistant services named esphome.<node>_<service>."""

    def __init__(self, hass: HomeAssistant, node: str, num_leds: int) -> None:
        self._hass = hass
        self._node = node.replace("-", "_")
        self.num_leds = num_leds
        self._lit: set[int] = set()

    async def _call(self, service: str, data: dict[str, Any]) -> None:
        await self._hass.services.async_call(
            "esphome", f"{self._node}_{service}", data, blocking=True
        )

    async def async_prepare(self) -> None:
        await self._call("clear_all", {})
        self._lit = set()

    async def async_set_leds(self, on: list[int]) -> None:
        target = set(on)
        # Only send the pixels that changed since the last frame.
        for idx in sorted(self._lit - target):
            await self._call("set_single_pixel",
                             {"index": idx, "red": 0, "green": 0, "blue": 0})
        for idx in sorted(target - self._lit):
            await self._call("set_single_pixel",
                             {"index": idx, "red": 255, "green": 255, "blue": 255})
        self._lit = target

    async def async_finish(self) -> None:
        await self._call("clear_all", {})
        self._lit = set()
