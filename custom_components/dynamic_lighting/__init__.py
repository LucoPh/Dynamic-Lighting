"""Dynamic Lighting: change brightness and color temperature through the day."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_REPLACES, PLATFORMS
from .controller import DynamicController

type DynamicConfigEntry = ConfigEntry[DynamicController]


async def async_setup_entry(hass: HomeAssistant, entry: DynamicConfigEntry) -> bool:
    """Set up from the settings."""
    if old_entry_id := entry.data.get(CONF_REPLACES):
        # Its settings were taken over. Both would adjust the same lights.
        if hass.config_entries.async_get_entry(old_entry_id):
            await hass.config_entries.async_remove(old_entry_id)
        hass.config_entries.async_update_entry(entry, data={})
    controller = DynamicController(hass, entry)
    entry.runtime_data = controller
    await controller.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Also called when a period is added, changed or removed
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: DynamicConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: DynamicConfigEntry) -> bool:
    """Stop."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: DynamicConfigEntry) -> None:
    """Clean up."""
    await DynamicController(hass, entry).async_remove()
