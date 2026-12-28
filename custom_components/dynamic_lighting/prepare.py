"""Set lights that are off, without switching them on (Zigbee2MQTT only).

Home Assistant itself cannot do this. Zigbee2MQTT can: with an explicit
"state": null it changes the brightness without touching on/off. The light must
allow that, which is what execute_if_off is for.
"""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

MQTT = "mqtt"
ORIGIN = "Zigbee2MQTT"


@callback
def async_zigbee2mqtt_config(hass: HomeAssistant, light: str) -> dict[str, Any] | None:
    """Return what Zigbee2MQTT told Home Assistant about a light, or None."""
    entity = er.async_get(hass).async_get(light)
    if entity is None or entity.platform != MQTT or entity.device_id is None:
        return None
    # Only import this when MQTT is in use
    from homeassistant.components.mqtt.debug_info import (  # noqa: PLC0415
        info_for_device,
    )

    try:
        entities = info_for_device(hass, entity.device_id)["entities"]
    except KeyError:
        return None  # MQTT has not started yet
    for info in entities:
        if info["entity_id"] != light:
            continue
        payload = info["discovery_data"]["payload"]
        if not isinstance(payload, dict):
            return None
        origin = payload.get("origin") or payload.get("o") or {}
        name = origin.get("name") if isinstance(origin, dict) else None
        return payload if name == ORIGIN else None
    return None


@callback
def async_find_topic(hass: HomeAssistant, light: str) -> str | None:
    """Return where to send commands for a Zigbee2MQTT light, or None."""
    config = async_zigbee2mqtt_config(hass, light)
    if config is None or config.get("schema") != "json":
        return None
    return config.get("command_topic")


async def _async_publish(
    hass: HomeAssistant, topic: str, payload: dict[str, Any]
) -> None:
    await hass.services.async_call(
        MQTT, "publish", {"topic": topic, "payload": json.dumps(payload)}, blocking=True
    )


async def async_allow(hass: HomeAssistant, topic: str, color_temp: bool) -> None:
    """Let the light accept changes while it is off."""
    payload: dict[str, Any] = {"level_config": {"execute_if_off": True}}
    if color_temp:
        payload["color_options"] = {"execute_if_off": True}
    await _async_publish(hass, topic, payload)


async def async_prepare(
    hass: HomeAssistant, topic: str, brightness: int, kelvin: int | None
) -> None:
    """Change the light without switching it on."""
    payload: dict[str, Any] = {
        "state": None,
        "brightness": max(1, round(brightness * 2.54)),
    }
    if kelvin:
        payload["color_temp"] = 1_000_000 // kelvin  # rounded like Home Assistant does
    await _async_publish(hass, topic, payload)
