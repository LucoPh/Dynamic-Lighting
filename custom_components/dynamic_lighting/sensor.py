"""Sensors that show what is going on."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import DynamicConfigEntry
from .entity import DynamicEntity
from .lights import light_name
from .schedule import active_period


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DynamicConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    controller = entry.runtime_data
    async_add_entities(
        [
            CurrentPeriodSensor(controller, "current_period"),
            ManualLightsSensor(controller, "manual_lights"),
        ]
    )


class CurrentPeriodSensor(DynamicEntity, SensorEntity):
    """Which period is active, and what each light should be set to."""

    _unrecorded_attributes = frozenset({"lights"})

    @property
    def native_value(self) -> str | None:
        """Return the active period, or several if lights differ."""
        now = dt_util.now()
        if self.controller.night_active(now):
            return "Night mode"
        names = {
            period.name
            for light in self.controller.lights
            if (period := active_period(self.controller.periods, light, now))
        }
        return ", ".join(sorted(names))[:255] or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the setting for each light."""
        now = dt_util.now()
        lights = {}
        for light in self.controller.lights:
            if light in self.controller.manual:
                lights[light] = "manual"
            elif target := self.controller.target(light, now):
                kelvin = f", {target.kelvin} K" if target.kelvin else ""
                lights[light] = f"{target.brightness}%{kelvin}"
        return {"lights": lights}


class ManualLightsSensor(DynamicEntity, SensorEntity):
    """How many lights were changed by hand."""

    @property
    def native_value(self) -> int:
        """Return the number of manual lights."""
        return len(self.controller.manual)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return which lights."""
        lights = sorted(self.controller.manual)
        return {
            "lights": lights,
            "names": [light_name(self.hass, light) for light in lights],
        }
