"""Dynamic Lighting: change brightness and color temperature through the day."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import NAME, OLD_NAME, PLATFORMS
from .controller import DaylightController

type DaylightConfigEntry = ConfigEntry[DaylightController]


async def async_setup_entry(hass: HomeAssistant, entry: DaylightConfigEntry) -> bool:
    """Set up from the settings."""
    if entry.title == OLD_NAME:
        hass.config_entries.async_update_entry(entry, title=NAME)
    controller = DaylightController(hass, entry)
    entry.runtime_data = controller
    await controller.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Also called when a period is added, changed or removed
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: DaylightConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: DaylightConfigEntry) -> bool:
    """Stop."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: DaylightConfigEntry) -> None:
    """Clean up."""
    await DaylightController(hass, entry).async_remove()
