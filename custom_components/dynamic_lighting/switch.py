"""Switches: the automation itself, night mode, and each light."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import DynamicConfigEntry
from .const import CONF_KEEP_MANUAL, CONF_NIGHT_MODE, CONF_RESET_TIME, NIGHT_SIGNAL
from .controller import DynamicController
from .entity import DynamicEntity
from .lights import light_name
from .schedule import active_period

LIGHT_KEY = "light_automatic"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DynamicConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches."""
    controller = entry.runtime_data
    entities: list[DynamicEntity] = [EnabledSwitch(controller, "enabled")]
    if controller.options[CONF_NIGHT_MODE] == NIGHT_SIGNAL:
        entities.append(NightSwitch(controller, "night_mode"))
    if controller.options[CONF_KEEP_MANUAL]:
        entities += [LightSwitch(controller, light) for light in controller.lights]
    _remove_old_lights(hass, entry, {entity.unique_id for entity in entities})
    async_add_entities(entities)


@callback
def _remove_old_lights(
    hass: HomeAssistant, entry: DynamicConfigEntry, current: set[str | None]
) -> None:
    """Remove the switches of lights that are no longer in a period."""
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_{LIGHT_KEY}_"
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.startswith(prefix) and entity.unique_id not in current:
            registry.async_remove(entity.entity_id)


class EnabledSwitch(DynamicEntity, SwitchEntity):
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


class NightSwitch(DynamicEntity, SwitchEntity):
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


class LightSwitch(DynamicEntity, SwitchEntity):
    """On while a light follows the schedule, off after a change by hand."""

    _unrecorded_attributes = frozenset({"light", "groups", "period", "until", "paused"})

    def __init__(self, controller: DynamicController, light: str) -> None:
        """Initialize."""
        super().__init__(controller, LIGHT_KEY)
        self._light = light
        self._attr_unique_id = f"{controller.entry.entry_id}_{LIGHT_KEY}_{light}"
        self._attr_translation_placeholders = {
            "light": light_name(controller.hass, light)
        }

    @property
    def is_on(self) -> bool:
        """Return if the light follows the schedule."""
        return self._light not in self.controller.manual

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what is shown in the window of the light."""
        now = dt_util.now()
        period = active_period(self.controller.periods, self._light, now)
        name = period.name if period else None
        return {
            "light": self._light,
            "groups": self.controller.groups.get(self._light, []),
            "period": "Night mode" if self.controller.night_active(now) else name,
            "until": self.controller.options[CONF_RESET_TIME][:5],
            "paused": not self.controller.enabled,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Hand the light back to the schedule."""
        await self.controller.async_reset_manual([self._light])

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Leave the light alone."""
        self.controller.async_set_manual(self._light)
