"""Switches: the automation itself, and night mode."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DaylightConfigEntry
from .const import CONF_NIGHT_MODE, NIGHT_SIGNAL
from .entity import DaylightEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DaylightConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches."""
    controller = entry.runtime_data
    entities: list[DaylightEntity] = [EnabledSwitch(controller, "enabled")]
    if controller.options[CONF_NIGHT_MODE] == NIGHT_SIGNAL:
        entities.append(NightSwitch(controller, "night_mode"))
    async_add_entities(entities)


class EnabledSwitch(DaylightEntity, SwitchEntity):
    """Pause and resume."""

    @property
    def is_on(self) -> bool:
        """Return if lights are being adjusted."""
        return self.controller.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Resume."""
        await self.controller.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Pause."""
        await self.controller.async_set_enabled(False)


class NightSwitch(DaylightEntity, SwitchEntity):
    """Night mode until the end of the night."""

    @property
    def is_on(self) -> bool:
        """Return if night mode is on."""
        return self.controller.night_since is not None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start night mode."""
        self.controller.start_night()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """End night mode."""
        await self.controller.async_end_night()
