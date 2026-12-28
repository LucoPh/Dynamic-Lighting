"""Adjust the lights and keep track of manual changes."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_BRIGHTNESS_PCT,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_MAX_COLOR_TEMP_KELVIN,
    ATTR_MIN_COLOR_TEMP_KELVIN,
    ATTR_SUPPORTED_COLOR_MODES,
    ATTR_TRANSITION,
    ColorMode,
    brightness_supported,
    color_supported,
    color_temp_supported,
)
from homeassistant.components.light import (
    DOMAIN as LIGHT_DOMAIN,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_DOMAIN,
    ATTR_ENTITY_ID,
    ATTR_SERVICE,
    EVENT_CALL_SERVICE,
    SERVICE_TOGGLE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BRIGHTNESS_MARGIN,
    CONF_DIMMING_CURVE,
    CONF_KEEP_MANUAL,
    CONF_KELVIN_MARGIN,
    CONF_LUMENS,
    CONF_NIGHT_BRIGHTNESS,
    CONF_NIGHT_END,
    CONF_NIGHT_KELVIN,
    CONF_NIGHT_MODE,
    CONF_NIGHT_START,
    CONF_NIGHT_TRIGGERS,
    CONF_PREPARE,
    CONF_PREPARE_ALL,
    CONF_RESET_TIME,
    DEFAULT_OPTIONS,
    DOMAIN,
    FADE_TO_OFF,
    NIGHT_ALWAYS,
    NIGHT_HOLD,
    NIGHT_OFF,
    NIGHT_SIGNAL,
    PREPARE_ALLOW_DELAY,
    PREPARE_DELAY,
    PREPARE_STEP_BRIGHTNESS,
    PREPARE_STEP_KELVIN,
    SETTLE,
    STEP_BRIGHTNESS,
    STEP_KELVIN,
    SUBENTRY_PERIOD,
    TRANSITION,
    TRANSITION_RESET,
    TRANSITION_TURNED_ON,
)
from .lights import expand_period, groups_of_lights
from .prepare import async_allow, async_find_topic, async_prepare
from .schedule import Period, active_period, in_window, last_occurrence

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
SAVE_DELAY = 5


@dataclass(frozen=True)
class Target:
    """What a light should be set to."""

    brightness: int
    kelvin: int | None
    source: str
    final: bool  # no further steps until something else starts


@dataclass(frozen=True)
class Sent:
    """What a light was last set to by us."""

    brightness: int
    kelvin: int | None
    source: str
    timestamp: float
    transition: int = TRANSITION


def _current(state: State) -> tuple[float, int | None]:
    """Return the brightness in percent and the color temperature of a light."""
    return (
        (state.attributes.get(ATTR_BRIGHTNESS) or 0) / 255 * 100,
        state.attributes.get(ATTR_COLOR_TEMP_KELVIN),
    )


class DynamicController:
    """Adjust the lights and keep track of manual changes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize."""
        self.hass = hass
        self.entry = entry
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self.options: dict[str, Any] = {**DEFAULT_OPTIONS, **entry.options}
        self.periods = [
            Period.from_data(subentry.title, expand_period(hass, subentry.data))
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_PERIOD
        ]
        self.lights = sorted({x for period in self.periods for x in period.lights})
        lumens = self.options[CONF_LUMENS]
        self._lumens = {x: lumens[x] for x in self.lights if lumens.get(x)}

        # The rooms and groups that each light is in, for the button in their window
        self.groups = groups_of_lights(hass, self.lights)
        self.enabled = True
        self.night_since: datetime | None = None
        self.manual: set[str] = set()
        self._sent: dict[str, Sent] = {}
        # Brightness and color temperature just before we sent something
        self._before: dict[str, tuple[float, int | None]] = {}
        # To tell who changed a light: what switched it on, and what switched lights off
        self._on_context: dict[str, str] = {}
        self._off_contexts: deque[str] = deque(maxlen=50)
        self._marked: dict[str, float] = {}
        # Lights that are off: what they are ready for, and which accept it
        self._prepared: dict[str, Target] = {}
        self._allowed: set[str] = set()
        self._prepare_timers: dict[str, Callable[[], None]] = {}
        self._prepare = set(
            self.lights
            if self.options[CONF_PREPARE_ALL]
            else self.options[CONF_PREPARE]
        )
        self._last_reset = dt_util.now()
        self._hold_until = 0.0
        self._checks: dict[str, Callable[[], None]] = {}
        self._unsub: list[Callable[[], None]] = []
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )

    # Starting and stopping

    async def async_start(self) -> None:
        """Restore what we knew and start following the clock."""
        if data := await self._store.async_load():
            self.enabled = data["enabled"]
            self.manual = set(data["manual"]) & set(self.lights)
            self._sent = {
                light: Sent(**sent)
                for light, sent in data["sent"].items()
                if light in self.lights
            }
            self._last_reset = dt_util.parse_datetime(data["last_reset"]) or (
                self._last_reset
            )
            # Not in older versions
            self._allowed = set(data.get("allowed", [])) & self._prepare
            self._prepared = {
                light: Target(**target)
                for light, target in data.get("prepared", {}).items()
                if light in self._prepare
            }
            if data["night_since"]:
                self.night_since = dt_util.parse_datetime(data["night_since"])
        if not self.options[CONF_KEEP_MANUAL]:
            self.manual.clear()
        self._expire(dt_util.now())

        self._unsub.append(
            async_track_time_change(self.hass, self._async_tick, second=0)
        )
        if self.lights:
            self._unsub.append(
                async_track_state_change_event(
                    self.hass, self.lights, self._light_changed
                )
            )
            self._unsub.append(
                self.hass.bus.async_listen(EVENT_CALL_SERVICE, self._service_called)
            )
        triggers = self.options[CONF_NIGHT_TRIGGERS]
        if triggers and self.options[CONF_NIGHT_MODE] == NIGHT_SIGNAL:
            self._unsub.append(
                async_track_state_change_event(
                    self.hass, triggers, self._night_triggered
                )
            )
        self._unsub.append(async_at_started(self.hass, self._async_started))

    async def async_stop(self) -> None:
        """Stop following the clock."""
        for unsub in self._unsub:
            unsub()
        self._unsub.clear()
        for cancel in self._checks.values():
            cancel()
        self._checks.clear()
        for cancel in self._prepare_timers.values():
            cancel()
        self._prepare_timers.clear()
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Forget everything."""
        await self._store.async_remove()

    async def _async_started(self, _hass: HomeAssistant) -> None:
        self.groups = groups_of_lights(self.hass, self.lights)
        await self.async_apply(force=True)

    @callback
    def _data(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "manual": sorted(self.manual),
            "sent": {light: vars(sent) for light, sent in self._sent.items()},
            "allowed": sorted(self._allowed),
            "prepared": {light: vars(x) for light, x in self._prepared.items()},
            "last_reset": self._last_reset.isoformat(),
            "night_since": self.night_since.isoformat() if self.night_since else None,
        }

    @callback
    def _updated(self) -> None:
        """Save and tell our entities."""
        self._store.async_delay_save(self._data, SAVE_DELAY)
        async_dispatcher_send(self.hass, self.signal)

    # What should a light be doing?

    def night_window(self, now: datetime) -> bool:
        """Return if it is the time of day for night mode."""
        return self.options[CONF_NIGHT_MODE] != NIGHT_OFF and in_window(
            now, self.options[CONF_NIGHT_START], self.options[CONF_NIGHT_END]
        )

    def night_active(self, now: datetime) -> bool:
        """Return if night mode decides the settings now."""
        return self.night_window(now) and (
            self.options[CONF_NIGHT_MODE] == NIGHT_ALWAYS
            or self.night_since is not None
        )

    def _scale(self, light: str) -> float:
        """Return the factor that makes bright bulbs match the dimmest one."""
        if light not in self._lumens:
            return 1
        ratio = min(self._lumens.values()) / self._lumens[light]
        return ratio ** (1 / self.options[CONF_DIMMING_CURVE])

    def target(self, light: str, now: datetime) -> Target | None:
        """Return what this light should be set to."""
        scale = self._scale(light)
        if self.night_active(now):
            brightness = self.options[CONF_NIGHT_BRIGHTNESS]
            kelvin = self.options[CONF_NIGHT_KELVIN]
            source, final = "night", True
        elif period := active_period(self.periods, light, now):
            brightness, kelvin, final = period.values(light, now)
            if light in period.individual:
                scale = 1  # its own values are meant literally
            source = period.name
        else:
            return None

        kelvin = round(kelvin)
        if state := self.hass.states.get(light):
            modes = state.attributes.get(ATTR_SUPPORTED_COLOR_MODES) or []
            if not brightness_supported(modes):
                return None
            if color_temp_supported(modes):
                low = state.attributes.get(ATTR_MIN_COLOR_TEMP_KELVIN) or kelvin
                high = state.attributes.get(ATTR_MAX_COLOR_TEMP_KELVIN) or kelvin
                kelvin = min(max(kelvin, low), high)
            elif not color_supported(modes):
                kelvin = None
        return Target(max(1, round(brightness * scale)), kelvin, source, final)

    # Adjusting

    async def _async_tick(self, _now: datetime) -> None:
        """Take the next step, once a minute."""
        now = dt_util.now()
        if now.minute % 10 == 0:
            self.groups = groups_of_lights(self.hass, self.lights)
        if self._expire(now):
            self._updated()
        if now.timestamp() >= self._hold_until:
            await self.async_apply()
        async_dispatcher_send(self.hass, self.signal)

    def _expire(self, now: datetime) -> bool:
        """End night mode and hand back manual lights when it is time."""
        changed = False
        if self.night_since and (
            self.options[CONF_NIGHT_MODE] != NIGHT_SIGNAL
            or not self.night_window(now)
            or self.night_since < last_occurrence(now, self.options[CONF_NIGHT_START])
        ):
            self.night_since = None
            changed = True
        reset = last_occurrence(now, self.options[CONF_RESET_TIME])
        if self._last_reset < reset:
            self._last_reset = now
            self._clear_manual()
            changed = True
        return changed

    async def async_apply(
        self,
        lights: Iterable[str] | None = None,
        *,
        force: bool = False,
        transition: int = TRANSITION,
    ) -> None:
        """Set lights that are on. Unless forced, only if the step is big enough."""
        if not self.enabled:
            return
        now = dt_util.now()
        calls = []
        for light in self.lights if lights is None else lights:
            state = self.hass.states.get(light)
            if light in self.manual or state is None:
                continue
            prepare = (
                state.state == STATE_OFF
                and light in self._prepare
                and async_find_topic(self.hass, light) is not None
            )
            if state.state != STATE_ON and not prepare:
                continue
            if (target := self.target(light, now)) is None:
                continue
            if prepare:
                # Never repeat what a light already has: with many lights, that
                # would keep the Zigbee network busy after every restart
                if light not in self._prepare_timers and self._worth_preparing(
                    light, target
                ):
                    calls.append(self._async_prepare(light, target))
                continue
            if force:
                self._cancel_check(light)
            elif light in self._checks or not self._worth_sending(light, target):
                # A change is being looked at (it may be manual), or too small
                continue
            self._before[light] = _current(state)
            self._sent[light] = Sent(
                target.brightness,
                target.kelvin,
                target.source,
                now.timestamp(),
                transition,
            )
            calls.append(self._async_set(light, target, transition))
        if calls:
            self._updated()
            await asyncio.gather(*calls)

    def _worth_sending(self, light: str, target: Target) -> bool:
        if (sent := self._sent.get(light)) is None or sent.source != target.source:
            return True
        brightness = abs(target.brightness - sent.brightness)
        kelvin = abs((target.kelvin or 0) - (sent.kelvin or 0))
        if target.final:
            return brightness > 0 or kelvin > 0
        return brightness >= STEP_BRIGHTNESS or kelvin >= STEP_KELVIN

    async def _async_set(self, light: str, target: Target, transition: int) -> None:
        data: dict[str, Any] = {
            ATTR_ENTITY_ID: light,
            ATTR_BRIGHTNESS_PCT: target.brightness,
            ATTR_TRANSITION: transition,
        }
        if target.kelvin is not None:
            data[ATTR_COLOR_TEMP_KELVIN] = target.kelvin
        try:
            await self.hass.services.async_call(
                LIGHT_DOMAIN, SERVICE_TURN_ON, data, blocking=True
            )
        except Exception as err:  # noqa: BLE001 - one bad light must not stop the rest
            _LOGGER.warning("Could not adjust %s: %s", light, err)

    # Lights that are off

    def _worth_preparing(self, light: str, target: Target) -> bool:
        if (ready := self._prepared.get(light)) is None:
            return True
        if ready.source != target.source or target.final:
            return ready != target
        return (
            abs(target.brightness - ready.brightness) >= PREPARE_STEP_BRIGHTNESS
            or abs((target.kelvin or 0) - (ready.kelvin or 0)) >= PREPARE_STEP_KELVIN
        )

    async def _async_prepare(self, light: str, target: Target) -> None:
        """Set a light that is off, so that it comes on the right way."""
        if (topic := async_find_topic(self.hass, light)) is None:
            return
        self._prepared[light] = target
        try:
            if light not in self._allowed:
                self._allowed.add(light)
                await async_allow(self.hass, topic, target.kelvin is not None)
                await asyncio.sleep(PREPARE_ALLOW_DELAY)
                state = self.hass.states.get(light)
                if state is None or state.state != STATE_OFF:
                    return
            await async_prepare(self.hass, topic, target.brightness, target.kelvin)
        except Exception as err:  # noqa: BLE001 - it still gets its setting when on
            self._prepared.pop(light, None)
            _LOGGER.warning("Could not prepare %s: %s", light, err)

    @callback
    def _prepare_later(self, light: str) -> None:
        """Prepare a light that was just switched off."""
        if cancel := self._prepare_timers.pop(light, None):
            cancel()

        async def prepare(_now: datetime) -> None:
            self._prepare_timers.pop(light, None)
            if dt_util.now().timestamp() >= self._hold_until:
                await self.async_apply([light])

        self._prepare_timers[light] = async_call_later(
            self.hass, PREPARE_DELAY, prepare
        )

    @callback
    def _cancel_prepare(self, light: str) -> None:
        self._prepared.pop(light, None)
        if cancel := self._prepare_timers.pop(light, None):
            cancel()

    # Noticing manual changes

    @callback
    def _service_called(self, event: Event) -> None:
        """Remember what switched lights off: fading to off is no manual change."""
        if event.data[ATTR_DOMAIN] in (LIGHT_DOMAIN, "homeassistant") and event.data[
            ATTR_SERVICE
        ] in (SERVICE_TURN_OFF, SERVICE_TOGGLE):
            self._off_contexts.append(event.context.id)

    @callback
    def _light_changed(self, event: Event[EventStateChangedData]) -> None:
        light = event.data["entity_id"]
        old, new = event.data["old_state"], event.data["new_state"]
        if new is None or new.state != STATE_ON:
            if new is not None and new.state == STATE_OFF:
                self._switched_off(light, old)
            self._cancel_check(light)
            if light in self._prepare:
                if new is None or new.state != STATE_OFF:
                    if old is not None and old.state in (STATE_ON, STATE_OFF):
                        # No power: it may have forgotten that it accepts changes
                        self._cancel_prepare(light)
                        self._allowed.discard(light)
                elif old is None or old.state != STATE_OFF:
                    if old is not None and old.state == STATE_ON:
                        self._prepared.pop(light, None)
                    self._prepare_later(light)
            return
        self._cancel_prepare(light)
        if not self.enabled:
            return
        if old is None or old.state != STATE_ON:
            self._on_context[light] = new.context.id
            if old is not None and old.state in (STATE_OFF, STATE_UNAVAILABLE):
                self.entry.async_create_task(
                    self.hass,
                    self.async_apply(
                        [light], force=True, transition=TRANSITION_TURNED_ON
                    ),
                )
            return
        if any(
            old.attributes.get(attr) != new.attributes.get(attr)
            for attr in (ATTR_BRIGHTNESS, ATTR_COLOR_TEMP_KELVIN, ATTR_COLOR_MODE)
        ):
            self._light_adjusted(light, new)

    @callback
    def _light_adjusted(self, light: str, new: State) -> None:
        """Find out if a light that is on was changed by hand or by us."""
        context = new.context
        if (
            not self.options[CONF_KEEP_MANUAL]
            or light in self.manual
            or (sent := self._sent.get(light)) is None
            or context.id in self._off_contexts
        ):
            return
        # Home Assistant knows who asked for this. Our own commands have no user and
        # no parent. A remote that is linked to the light has neither, so without
        # them it can still be a change by hand.
        by_someone = context.user_id is not None or context.parent_id is not None
        if by_someone and context.id != self._on_context.get(light):
            if self._differs(new, sent):
                self._mark_manual(light)
            return
        # When it changed, which can be a while ago if Home Assistant is busy
        since = new.last_updated.timestamp() - sent.timestamp
        if since > sent.transition + SETTLE:
            # We are not adjusting it, so this is not ours
            manual = self._differs(new, sent)
        else:
            # A light that was just switched on may first report old values
            manual = sent.transition > TRANSITION_TURNED_ON and self._outside(
                light, new, sent
            )
            if not manual and light not in self._checks:
                self._check_later(light, max(1, sent.transition + SETTLE - since))
        if manual:
            self._mark_manual(light)
            self._marked[light] = dt_util.now().timestamp()

    @callback
    def _check_later(self, light: str, delay: float) -> None:
        @callback
        def check(_now: datetime) -> None:
            self._checks.pop(light, None)
            state = self.hass.states.get(light)
            if state and dt_util.now().timestamp() - state.last_updated.timestamp() < 1:
                self._check_later(light, 1)  # still changing
            else:
                self._check_manual(light)

        self._checks[light] = async_call_later(self.hass, delay, check)

    @callback
    def _cancel_check(self, light: str) -> None:
        if cancel := self._checks.pop(light, None):
            cancel()

    @callback
    def _check_manual(self, light: str) -> None:
        """Mark a light as manual if it differs from what we sent."""
        state = self.hass.states.get(light)
        sent = self._sent.get(light)
        if state is None or state.state != STATE_ON or sent is None:
            return
        if self._differs(state, sent):
            self._mark_manual(light)

    @callback
    def _switched_off(self, light: str, old: State | None) -> None:
        """Decide now about a light that is switched off before the check."""
        now = dt_util.now().timestamp()
        marked = self._marked.pop(light, None)
        if old is None or old.state != STATE_ON:
            return
        if now - old.last_updated.timestamp() < 1:
            # It was changing until the end, so it was probably fading to off
            if marked is not None and now - marked < FADE_TO_OFF:
                self.manual.discard(light)
                self._updated()
            return
        if light not in self._checks or (sent := self._sent.get(light)) is None:
            return
        # Halfway our own change, any value in between can be ours
        if now - sent.timestamp > sent.transition and self._differs(old, sent):
            self._mark_manual(light)

    @callback
    def _mark_manual(self, light: str) -> None:
        self._cancel_check(light)
        self.manual.add(light)
        self._updated()

    def _outside(self, light: str, state: State, sent: Sent) -> bool:
        """Return if a light is not between where it was and what we sent."""
        brightness, kelvin = _current(state)
        old_brightness, old_kelvin = self._before.get(light, (brightness, kelvin))
        margin = self.options[CONF_BRIGHTNESS_MARGIN]
        low, high = sorted((old_brightness, sent.brightness))
        if not low - margin <= brightness <= high + margin:
            return True
        if kelvin is None or old_kelvin is None or sent.kelvin is None:
            return False
        margin = self.options[CONF_KELVIN_MARGIN]
        low, high = sorted((old_kelvin, sent.kelvin))
        return not low - margin <= kelvin <= high + margin

    def _differs(self, state: State, sent: Sent) -> bool:
        """Return if a light is not at what we sent."""
        brightness, kelvin = _current(state)
        if abs(brightness - sent.brightness) > self.options[CONF_BRIGHTNESS_MARGIN]:
            return True
        attrs = state.attributes
        if not color_temp_supported(attrs.get(ATTR_SUPPORTED_COLOR_MODES) or []):
            return False
        if kelvin is not None and sent.kelvin is not None:
            return abs(kelvin - sent.kelvin) > self.options[CONF_KELVIN_MARGIN]
        return attrs.get(ATTR_COLOR_MODE) not in (
            None,
            ColorMode.UNKNOWN,
            ColorMode.COLOR_TEMP,
            ColorMode.BRIGHTNESS,
        )

    @callback
    def _clear_manual(self, lights: Iterable[str] | None = None) -> None:
        for light in list(self.lights if lights is None else lights):
            self.manual.discard(light)
            self._marked.pop(light, None)
            self._cancel_check(light)

    # Controls

    async def async_reset_manual(self, lights: Iterable[str] | None = None) -> None:
        """Hand lights back to the schedule, all of them if none are given."""
        self._clear_manual(lights)
        self._updated()
        # Somebody asked for this and is probably watching, so do not fade slowly
        await self.async_apply(lights, force=True, transition=TRANSITION_RESET)

    @callback
    def async_set_manual(self, light: str) -> None:
        """Leave a light alone, as if it was changed by hand."""
        self._mark_manual(light)

    async def async_set_enabled(self, enabled: bool) -> None:
        """Pause or resume."""
        self.enabled = enabled
        for light in list(self._checks):
            self._cancel_check(light)
        self._updated()
        await self.async_apply(force=True)

    @callback
    def _night_triggered(self, event: Event[EventStateChangedData]) -> None:
        """React to the bedside button."""
        old, new = event.data["old_state"], event.data["new_state"]
        ignored = (STATE_UNAVAILABLE, STATE_UNKNOWN)
        if new is None or old is None or new.state in ignored:
            return
        if new.domain in ("binary_sensor", "input_boolean", "switch"):
            pressed = old.state == STATE_OFF and new.state == STATE_ON
        else:
            # Buttons, events and scenes have the time of use as their state
            pressed = old.state != STATE_UNAVAILABLE and old.state != new.state
        if pressed:
            self.start_night()

    @callback
    def start_night(self) -> None:
        """Start night mode, if it is that time of day."""
        now = dt_util.now()
        if (
            self.options[CONF_NIGHT_MODE] == NIGHT_SIGNAL
            and self.enabled
            and self.night_window(now)
        ):
            self.night_since = now
            self._clear_manual()
            # The button is probably switching the lights off. Sending anything
            # now could switch them back on, so wait before adjusting the rest.
            self._hold_until = now.timestamp() + NIGHT_HOLD
            self._unsub.append(
                async_call_later(self.hass, NIGHT_HOLD, self._async_after_hold)
            )
        self._updated()

    async def _async_after_hold(self, _now: datetime) -> None:
        await self.async_apply(force=True)

    async def async_end_night(self) -> None:
        """End night mode early."""
        self.night_since = None
        self._hold_until = 0
        self._updated()
        await self.async_apply(force=True)
