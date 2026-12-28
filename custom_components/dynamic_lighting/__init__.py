"""Dynamic Lighting: change brightness and color temperature through the day."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CONF_LIGHTS, CONF_REPLACES, DOMAIN, PLATFORMS, SERVICE_RESET_MANUAL
from .controller import DynamicController
from .lights import individual_lights

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type DynamicConfigEntry = ConfigEntry[DynamicController]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Add the action."""

    async def reset_manual(call: ServiceCall) -> None:
        """Hand some or all lights back to the schedule."""
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError("Dynamic Lighting is not set up")
        controller: DynamicController = entries[0].runtime_data
        if CONF_LIGHTS not in call.data:
            await controller.async_reset_manual()
            return
        lights = individual_lights(hass, call.data[CONF_LIGHTS])
        if unknown := sorted(set(lights) - set(controller.lights)):
            raise ServiceValidationError(
                f"Not in any period of Dynamic Lighting: {', '.join(unknown)}"
            )
        await controller.async_reset_manual(lights)

    hass.services.async_register(
        DOMAIN,
        SERVICE_RESET_MANUAL,
        reset_manual,
        vol.Schema({vol.Optional(CONF_LIGHTS): cv.entity_ids}),
    )
    return True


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
