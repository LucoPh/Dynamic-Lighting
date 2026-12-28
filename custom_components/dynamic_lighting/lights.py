"""Helpers for light entities."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import CONF_INDIVIDUAL, CONF_LIGHTS
from .prepare import MQTT, async_zigbee2mqtt_config

ATTR_GROUP_ENTITIES = "group_entities"  # not in older versions of Home Assistant


def light_name(hass: HomeAssistant, light: str) -> str:
    """Return a readable name, also if the light is not there yet."""
    if state := hass.states.get(light):
        return state.name
    return light.partition(".")[2].replace("_", " ").capitalize()


@callback
def group_members(hass: HomeAssistant, light: str) -> list[str]:
    """Return the lights in a room or group, or nothing for a single light."""
    if state := hass.states.get(light):
        for attribute in (ATTR_GROUP_ENTITIES, ATTR_ENTITY_ID):
            members = state.attributes.get(attribute)
            if isinstance(members, (list, tuple, set, frozenset)) and members:
                return sorted(x for x in members if x.startswith("light."))
    # Older versions of Home Assistant ignore what Zigbee2MQTT tells about groups
    config = async_zigbee2mqtt_config(hass, light)
    if config is None or not isinstance(unique_ids := config.get("group"), list):
        return []
    registry = er.async_get(hass)
    found = (registry.async_get_entity_id("light", MQTT, x) for x in unique_ids)
    return sorted(x for x in found if x)


@callback
def groups_of_lights(
    hass: HomeAssistant, lights: Iterable[str]
) -> dict[str, list[str]]:
    """Return for each light the rooms and groups that it is in."""
    result: dict[str, list[str]] = {light: [] for light in lights}
    for group in sorted(hass.states.async_entity_ids("light")):
        if not group_members(hass, group):
            continue
        for light in individual_lights(hass, [group]):
            if light in result:
                result[light].append(group)
    return result


def expand_period(hass: HomeAssistant, data: Mapping[str, Any]) -> dict[str, Any]:
    """Replace groups in the settings of a period by the lights in them.

    The forms do this too, but a group can have been saved as if it was one light.
    """
    individual = data.get(CONF_INDIVIDUAL, {})
    values = {}
    for light, own in individual.items():
        for member in individual_lights(hass, [light]):
            if member == light or member not in individual:
                values[member] = own
    return {
        **data,
        CONF_LIGHTS: individual_lights(hass, data[CONF_LIGHTS]),
        CONF_INDIVIDUAL: values,
    }


def individual_lights(hass: HomeAssistant, lights: list[str]) -> list[str]:
    """Replace rooms and groups by the lights in them.

    Adjusting a group would also switch on the lights in it that are off.
    """
    result: list[str] = []
    seen: set[str] = set()

    def add(light: str) -> None:
        if light in seen:
            return
        seen.add(light)
        if members := group_members(hass, light):
            for member in members:
                add(member)
        else:
            result.append(light)

    for light in lights:
        add(light)
    return result
