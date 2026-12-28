"""Button that hands manual lights back to the schedule."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DynamicConfigEntry
from .entity import DynamicEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DynamicConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the button."""
    async_add_entities([ResetButton(entry.runtime_data, "reset_manual")])


class ResetButton(DynamicEntity, ButtonEntity):
    """Hand manual lights back to the schedule."""

    async def async_press(self) -> None:
        """Reset."""
        await self.controller.async_reset_manual()
