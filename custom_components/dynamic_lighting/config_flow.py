"""Forms for setting up and changing Dynamic Lighting."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components.light import (
    ATTR_SUPPORTED_COLOR_MODES,
    brightness_supported,
    color_supported,
    color_temp_supported,
)
from homeassistant.config_entries import (
    SOURCE_USER,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector

from .const import (
    CONF_BRIGHTNESS_END,
    CONF_BRIGHTNESS_MARGIN,
    CONF_BRIGHTNESS_START,
    CONF_CUSTOMIZE,
    CONF_DIMMING_CURVE,
    CONF_END,
    CONF_GO_BACK,
    CONF_INDIVIDUAL,
    CONF_KEEP_MANUAL,
    CONF_KELVIN_END,
    CONF_KELVIN_MARGIN,
    CONF_KELVIN_START,
    CONF_LIGHTS,
    CONF_LUMENS,
    CONF_NAME,
    CONF_NIGHT_BRIGHTNESS,
    CONF_NIGHT_END,
    CONF_NIGHT_KELVIN,
    CONF_NIGHT_MODE,
    CONF_NIGHT_START,
    CONF_NIGHT_TRIGGERS,
    CONF_PREPARE,
    CONF_PREPARE_ALL,
    CONF_REPLACES,
    CONF_RESET_TIME,
    CONF_START,
    CONF_USE,
    DEFAULT_OPTIONS,
    DOMAIN,
    NAME,
    NIGHT_ALWAYS,
    NIGHT_OFF,
    NIGHT_SIGNAL,
    OLD_DOMAIN,
    SUBENTRY_PERIOD,
)
from .prepare import async_find_topic
from .schedule import clock, day_start, seconds


def _number(
    low: float, high: float, step: float, unit: str | None = None, slider: bool = True
) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=low,
        max=high,
        step=step,
        mode=selector.NumberSelectorMode.SLIDER
        if slider
        else selector.NumberSelectorMode.BOX,
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


PERCENT = _number(1, 100, 1, "%")
KELVIN = _number(2000, 6500, 50, "K")
TIME = selector.TimeSelector()
# Home Assistant has no back button in its forms, so it is a field of its own
GO_BACK = {vol.Optional(CONF_GO_BACK, default=False): selector.BooleanSelector()}

VALUES = {
    vol.Required(CONF_BRIGHTNESS_START): PERCENT,
    vol.Required(CONF_BRIGHTNESS_END): PERCENT,
    vol.Required(CONF_KELVIN_START): KELVIN,
    vol.Required(CONF_KELVIN_END): KELVIN,
}
# Lights are only known at run time, so the fields in their sections cannot be
# translated and need readable names of their own.
VALUE_NAMES = {
    CONF_BRIGHTNESS_START: "Brightness at the start",
    CONF_BRIGHTNESS_END: "Brightness at the end",
    CONF_KELVIN_START: "Color temperature at the start",
    CONF_KELVIN_END: "Color temperature at the end",
}
SAVED = "Your changes are saved."
NIGHT_NAMES = {
    NIGHT_OFF: "Never",
    NIGHT_ALWAYS: "Every night",
    NIGHT_SIGNAL: "Only after a button or switch",
}

PERIOD_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): selector.TextSelector(),
        vol.Required(CONF_LIGHTS): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="light", multiple=True)
        ),
        vol.Required(CONF_START): TIME,
        vol.Required(CONF_END): TIME,
        **VALUES,
    }
)
ADD_PERIOD_SCHEMA = PERIOD_SCHEMA.extend(
    {vol.Required(CONF_CUSTOMIZE): selector.BooleanSelector()}
)
PERIOD_SETTINGS_SCHEMA = vol.Schema(
    {
        # Checked by us, so that going back is possible without lights
        vol.Optional(CONF_LIGHTS): PERIOD_SCHEMA.schema[CONF_LIGHTS],
        **VALUES,
        vol.Required(CONF_CUSTOMIZE): selector.BooleanSelector(),
        **GO_BACK,
    }
)
NIGHT_VALUES = {
    vol.Required(CONF_NIGHT_BRIGHTNESS): PERCENT,
    vol.Required(CONF_NIGHT_KELVIN): KELVIN,
}
NIGHT_ALWAYS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NIGHT_START): TIME,
        vol.Required(CONF_NIGHT_END): TIME,
        **NIGHT_VALUES,
    }
)
NIGHT_SIGNAL_SCHEMA = NIGHT_ALWAYS_SCHEMA.extend(
    {
        vol.Optional(CONF_NIGHT_TRIGGERS): selector.EntitySelector(
            selector.EntitySelectorConfig(
                domain=[
                    "event",
                    "button",
                    "input_button",
                    "binary_sensor",
                    "input_boolean",
                    "scene",
                ],
                multiple=True,
            )
        ),
    }
)
MANUAL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_RESET_TIME): TIME,
        vol.Required(CONF_BRIGHTNESS_MARGIN): _number(1, 20, 1, "%"),
        vol.Required(CONF_KELVIN_MARGIN): _number(50, 500, 50, "K"),
    }
)

# The first setup asks for this many periods on one screen. More can be added later.
SLOTS = [f"period_{number}" for number in range(1, 7)]
SUGGESTED_TIMES = {
    "period_1": {CONF_NAME: "Day", CONF_START: "06:00:00", CONF_END: "18:00:00"},
    "period_2": {CONF_NAME: "Evening", CONF_START: "18:00:00", CONF_END: "22:00:00"},
}
DAY_VALUES = {
    CONF_BRIGHTNESS_START: 100,
    CONF_BRIGHTNESS_END: 100,
    CONF_KELVIN_START: 4500,
    CONF_KELVIN_END: 4500,
}
EVENING_VALUES = {
    CONF_BRIGHTNESS_START: 100,
    CONF_BRIGHTNESS_END: 30,
    CONF_KELVIN_START: 4500,
    CONF_KELVIN_END: 2200,
}


def _go_back(user_input: dict[str, Any]) -> bool:
    """Take the back field out of a form and return if it was used."""
    return user_input.pop(CONF_GO_BACK, False)


def _next_values(previous: Mapping[str, Any] | None) -> dict[str, Any]:
    """Suggest lights and values that carry on where the previous period ended."""
    if previous is None:
        return {**DAY_VALUES, CONF_CUSTOMIZE: False}
    return {
        CONF_LIGHTS: previous[CONF_LIGHTS],
        CONF_BRIGHTNESS_START: previous[CONF_BRIGHTNESS_END],
        CONF_BRIGHTNESS_END: previous[CONF_BRIGHTNESS_END],
        CONF_KELVIN_START: previous[CONF_KELVIN_END],
        CONF_KELVIN_END: previous[CONF_KELVIN_END],
        CONF_CUSTOMIZE: False,
    }


def _individual_lights(hass: HomeAssistant, lights: list[str]) -> list[str]:
    """Replace rooms and groups by the lights in them.

    Adjusting a group would also switch on the lights in it that are off.
    """
    result: list[str] = []
    seen: set[str] = set()

    def add(light: str) -> None:
        if light in seen:
            return
        seen.add(light)
        state = hass.states.get(light)
        members = state.attributes.get(ATTR_ENTITY_ID) if state else None
        if isinstance(members, (list, tuple, set, frozenset)) and members:
            for member in sorted(members):
                if member.startswith("light."):
                    add(member)
        else:
            result.append(light)

    for light in lights:
        add(light)
    return result


def _clean_period(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> tuple[str, dict[str, Any], dict[str, str]]:
    """Return the name, the data and any errors."""
    data = {**user_input}
    data.pop(CONF_CUSTOMIZE, None)
    name = data.pop(CONF_NAME).strip()
    data[CONF_LIGHTS] = _individual_lights(hass, data[CONF_LIGHTS])
    errors = {}
    if not name:
        errors[CONF_NAME] = "no_name"
    if not data[CONF_LIGHTS]:
        errors[CONF_LIGHTS] = "no_lights"
    return name, data, errors


def _light_fields(hass: HomeAssistant, lights: list[str]) -> dict[str, str]:
    """Return a readable field name for each light."""
    fields = {}
    for light in lights:
        state = hass.states.get(light)
        fields[f"{state.name} ({light})" if state else light] = light
    return fields


def _lumens_schema(fields: dict[str, str], current: Mapping[str, Any]) -> vol.Schema:
    lumens = current[CONF_LUMENS]
    schema: dict[Any, Any] = {
        vol.Optional(
            field, description={"suggested_value": lumens.get(light)}
        ): _number(1, 20000, 1, "lm", slider=False)
        for field, light in fields.items()
    }
    schema[vol.Required(CONF_DIMMING_CURVE, default=current[CONF_DIMMING_CURVE])] = (
        _number(1, 4, 0.1)
    )
    return vol.Schema({**schema, **GO_BACK})


def _clean_lumens(fields: dict[str, str], user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_LUMENS: {
            light: user_input[field]
            for field, light in fields.items()
            if user_input.get(field)
        },
        CONF_DIMMING_CURVE: user_input[CONF_DIMMING_CURVE],
    }


def _supported_values(hass: HomeAssistant, light: str) -> list[str]:
    """Return the values that a light can use. Without information, all of them."""
    state = hass.states.get(light)
    modes = state.attributes.get(ATTR_SUPPORTED_COLOR_MODES) if state else None
    if not modes:
        return list(VALUE_NAMES)
    if not brightness_supported(modes):
        return []
    if color_temp_supported(modes) or color_supported(modes):
        return list(VALUE_NAMES)
    return [CONF_BRIGHTNESS_START, CONF_BRIGHTNESS_END]


def _times_schema(times: Mapping[str, Mapping[str, Any]]) -> vol.Schema:
    """Return a section for each period, open if it is used."""
    fields: dict[Any, Any] = {}
    for slot in SLOTS:
        values = times.get(slot, {})
        used = values.get(CONF_USE, False)
        fields[vol.Required(slot)] = section(
            vol.Schema(
                {
                    vol.Required(CONF_USE, default=used): selector.BooleanSelector(),
                    **{
                        vol.Optional(
                            key, description={"suggested_value": values.get(key)}
                        ): field
                        for key, field in (
                            (CONF_NAME, selector.TextSelector()),
                            (CONF_START, TIME),
                            (CONF_END, TIME),
                        )
                    },
                }
            ),
            {"collapsed": not used},
        )
    return vol.Schema(fields)


def _keep_individual(
    previous: Mapping[str, Any], data: Mapping[str, Any]
) -> dict[str, Any]:
    """Return the own values of lights that are still in the period."""
    return {
        light: values
        for light, values in previous.get(CONF_INDIVIDUAL, {}).items()
        if light in data[CONF_LIGHTS]
    }


class _IndividualLights:
    """One form with the values of every light in a period.

    Used while adding a period and while changing one, so it works on
    self._period and calls _individual_done at the end.
    """

    _period: dict[str, Any]

    async def _individual_done(self) -> Any:
        raise NotImplementedError

    async def _individual_back(self) -> Any:
        raise NotImplementedError

    async def async_step_lights(self, user_input: dict[str, Any] | None = None) -> Any:
        """Set the values of each light."""
        lights = {
            field: light
            for field, light in _light_fields(
                self.hass, self._period[CONF_LIGHTS]
            ).items()
            if _supported_values(self.hass, light)
        }
        shared = {key: self._period[key] for key in VALUE_NAMES}
        individual = self._period.get(CONF_INDIVIDUAL, {})
        if user_input is not None:
            back = _go_back(user_input)
            chosen = {
                light: {
                    key: user_input[field][VALUE_NAMES[key]]
                    for key in _supported_values(self.hass, light)
                }
                for field, light in lights.items()
            }
            self._period = {
                **self._period,
                # Lights left at the shared values keep following the period
                CONF_INDIVIDUAL: {
                    light: values
                    for light, values in chosen.items()
                    if any(value != shared[key] for key, value in values.items())
                },
            }
            if back:
                return await self._individual_back()
            return await self._individual_done()

        schema: dict[Any, Any] = {}
        for field, light in lights.items():
            supported = _supported_values(self.hass, light)
            values = {**shared, **individual.get(light, {})}
            schema[vol.Required(field)] = section(
                vol.Schema(
                    {
                        vol.Required(VALUE_NAMES[key], default=values[key]): PERCENT
                        if key in (CONF_BRIGHTNESS_START, CONF_BRIGHTNESS_END)
                        else KELVIN
                        for key in supported
                    }
                ),
                {"collapsed": light not in individual},
            )
        return self.async_show_form(
            step_id="lights", data_schema=vol.Schema({**schema, **GO_BACK})
        )


class _NightMode:
    """First choose when to use night mode, then only what belongs to it."""

    _night_back: str  # step before night mode

    async def _night_done(self, changes: dict[str, Any]) -> ConfigFlowResult:
        raise NotImplementedError

    def _night_current(self) -> dict[str, Any]:
        raise NotImplementedError

    async def async_step_night(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose when to use night mode."""
        return self.async_show_menu(
            step_id="night",
            menu_options=[
                "night_signal",
                "night_always",
                "night_off",
                self._night_back,
            ],
            description_placeholders={
                "current": NIGHT_NAMES[self._night_current()[CONF_NIGHT_MODE]]
            },
        )

    async def async_step_night_off(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Never: nothing else to ask."""
        return await self._night_done({CONF_NIGHT_MODE: NIGHT_OFF})

    async def async_step_night_always(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Every night, between two times."""
        if user_input is not None:
            if _go_back(user_input):
                return await self.async_step_night()
            return await self._night_done({CONF_NIGHT_MODE: NIGHT_ALWAYS, **user_input})
        return self.async_show_form(
            step_id="night_always",
            data_schema=self.add_suggested_values_to_schema(
                NIGHT_ALWAYS_SCHEMA.extend(GO_BACK), self._night_current()
            ),
        )

    async def async_step_night_signal(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """After a button, but only between two times."""
        if user_input is not None:
            if _go_back(user_input):
                return await self.async_step_night()
            return await self._night_done(
                {
                    CONF_NIGHT_MODE: NIGHT_SIGNAL,
                    CONF_NIGHT_TRIGGERS: [],
                    **user_input,
                }
            )
        return self.async_show_form(
            step_id="night_signal",
            data_schema=self.add_suggested_values_to_schema(
                NIGHT_SIGNAL_SCHEMA.extend(GO_BACK), self._night_current()
            ),
        )


class DynamicConfigFlow(_IndividualLights, _NightMode, ConfigFlow, domain=DOMAIN):
    """First setup: all times, the lights of each period, night mode and bulbs."""

    _night_back = "last_period"

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        # Times and settings per slot, kept while going back and forth
        self._times: dict[str, dict[str, Any]] = {
            slot: {CONF_USE: True, **times} for slot, times in SUGGESTED_TIMES.items()
        }
        self._settings: dict[str, dict[str, Any]] = {}
        self._index = 0
        self._period = {}
        self._night: dict[str, Any] = {}

    @property
    def _slots(self) -> list[str]:
        return [slot for slot in SLOTS if self._times.get(slot, {}).get(CONF_USE)]

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the form for later changes."""
        return DynamicOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return what can be added later."""
        return {SUBENTRY_PERIOD: PeriodSubentryFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start with the times, or with the settings from before the new name."""
        if self.hass.config_entries.async_entries(OLD_DOMAIN):
            return self.async_show_menu(
                step_id="user", menu_options=["take_over", "times"]
            )
        return await self.async_step_times()

    async def async_step_take_over(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Copy the old settings. The old entry is removed once we are set up."""
        old = self.hass.config_entries.async_entries(OLD_DOMAIN)[0]
        return self.async_create_entry(
            title=NAME,
            data={CONF_REPLACES: old.entry_id},
            options=dict(old.options),
            subentries=[
                ConfigSubentryData(
                    data=dict(subentry.data),
                    subentry_type=subentry.subentry_type,
                    title=subentry.title,
                    unique_id=subentry.unique_id,
                )
                for subentry in old.subentries.values()
            ],
        )

    async def async_step_times(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask when the periods are."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._times = {slot: dict(times) for slot, times in user_input.items()}
            used = [self._times[slot] for slot in self._slots]
            for times in used:
                times[CONF_NAME] = (times.get(CONF_NAME) or "").strip()
            if not used:
                errors["base"] = "no_periods"
            elif not all(
                times.get(key)
                for times in used
                for key in (CONF_NAME, CONF_START, CONF_END)
            ):
                errors["base"] = "incomplete"
            else:
                self._index = 0
                return self._show_settings()
        return self.async_show_form(
            step_id="times", data_schema=_times_schema(self._times), errors=errors
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the lights and values of one period."""
        if user_input is None:
            return self._show_settings()
        if _go_back(user_input):
            if self._index == 0:
                return await self.async_step_times()
            self._index -= 1
            return self._show_settings()
        customize = user_input.pop(CONF_CUSTOMIZE)
        lights = _individual_lights(self.hass, user_input.get(CONF_LIGHTS, []))
        if not lights:
            return self._show_settings(
                {**user_input, CONF_CUSTOMIZE: customize}, {CONF_LIGHTS: "no_lights"}
            )
        self._period = {**user_input, CONF_LIGHTS: lights}
        if customize:
            # Filled in before, if we went back
            self._period[CONF_INDIVIDUAL] = _keep_individual(
                self._settings.get(self._slots[self._index], {}), self._period
            )
            return await self.async_step_lights()
        return await self._individual_done()

    def _show_settings(
        self,
        values: dict[str, Any] | None = None,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        slots = self._slots
        slot = slots[self._index]
        times = self._times[slot]
        if values is None and (known := self._settings.get(slot)):
            values = {**known, CONF_CUSTOMIZE: bool(known.get(CONF_INDIVIDUAL))}
        elif values is None:
            previous = self._settings[slots[self._index - 1]] if self._index else None
            values = _next_values(previous)
            if self._index == 1:
                values.update(EVENING_VALUES)
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                PERIOD_SETTINGS_SCHEMA, values
            ),
            errors=errors,
            description_placeholders={
                "name": times[CONF_NAME],
                "start": times[CONF_START][:5],
                "end": times[CONF_END][:5],
                "number": str(self._index + 1),
                "total": str(len(slots)),
            },
        )

    async def _individual_done(self) -> ConfigFlowResult:
        """Keep the settings and go to the next period, or to night mode."""
        self._settings[self._slots[self._index]] = self._period
        if self._index + 1 < len(self._slots):
            self._index += 1
            return self._show_settings()
        return await self.async_step_night()

    async def _individual_back(self) -> ConfigFlowResult:
        self._settings[self._slots[self._index]] = self._period
        return self._show_settings({**self._period, CONF_CUSTOMIZE: True})

    async def async_step_last_period(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Go back from night mode."""
        self._index = len(self._slots) - 1
        return self._show_settings()

    def _day_start(self) -> str:
        return day_start(self._times[slot][CONF_START] for slot in self._slots)

    def _night_current(self) -> dict[str, Any]:
        return {**DEFAULT_OPTIONS, CONF_NIGHT_END: self._day_start(), **self._night}

    async def _night_done(self, changes: dict[str, Any]) -> ConfigFlowResult:
        self._night = changes
        return await self.async_step_match()

    async def async_step_match(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose whether to match bulbs."""
        return self.async_show_menu(
            step_id="match", menu_options=["lumens", "finish", "night"]
        )

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Finish without matching bulbs."""
        return self._create({})

    def _create(self, lumens: dict[str, Any]) -> ConfigFlowResult:
        old = self.hass.config_entries.async_entries(OLD_DOMAIN)
        return self.async_create_entry(
            title=NAME,
            data={CONF_REPLACES: old[0].entry_id} if old else {},
            options={
                **DEFAULT_OPTIONS,
                CONF_RESET_TIME: self._day_start(),
                CONF_NIGHT_END: self._day_start(),
                **self._night,
                **lumens,
            },
            subentries=[
                ConfigSubentryData(
                    data={
                        CONF_START: self._times[slot][CONF_START],
                        CONF_END: self._times[slot][CONF_END],
                        **self._settings[slot],
                    },
                    subentry_type=SUBENTRY_PERIOD,
                    title=self._times[slot][CONF_NAME],
                    unique_id=None,
                )
                for slot in self._slots
            ],
        )

    async def async_step_lumens(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the lumens of each light."""
        lights = sorted(
            {x for slot in self._slots for x in self._settings[slot][CONF_LIGHTS]}
        )
        fields = _light_fields(self.hass, lights)
        if user_input is not None:
            if _go_back(user_input):
                return await self.async_step_match()
            return self._create(_clean_lumens(fields, user_input))
        return self.async_show_form(
            step_id="lumens", data_schema=_lumens_schema(fields, DEFAULT_OPTIONS)
        )


class PeriodSubentryFlow(_IndividualLights, ConfigSubentryFlow):
    """Add or change a period."""

    def __init__(self) -> None:
        """Initialize."""
        self._name = ""
        self._period = {}
        self._saved = False

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a period."""
        if user_input is not None:
            name, data, errors = _clean_period(self.hass, user_input)
            if errors:
                return self._show_user(user_input, errors)
            customize = user_input[CONF_CUSTOMIZE]
            if customize:
                data[CONF_INDIVIDUAL] = _keep_individual(self._period, data)
            self._name, self._period = name, data
            if customize:
                return await self.async_step_lights()
            return await self._individual_done()
        periods = [
            subentry.data
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_type == SUBENTRY_PERIOD
        ]
        values = _next_values(periods[-1] if periods else None)
        values[CONF_NAME] = f"Period {len(periods) + 1}"
        if periods:
            values[CONF_START] = periods[-1][CONF_END]
            values[CONF_END] = clock(seconds(periods[-1][CONF_END]) + 3600)
        return self._show_user(values)

    def _show_user(
        self, values: dict[str, Any], errors: dict[str, str] | None = None
    ) -> SubentryFlowResult:
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(ADD_PERIOD_SCHEMA, values),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose what to change. Every screen returns here."""
        subentry = self._get_reconfigure_subentry()
        self._name, self._period = subentry.title, dict(subentry.data)
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["period", "lights", "done"],
            description_placeholders={
                "name": self._name,
                "status": SAVED if self._saved else "",
            },
        )

    async def async_step_done(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Close. Changes are already saved."""
        return self.async_abort(reason="done")

    async def async_step_period(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change the period itself."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if _go_back(user_input):
                return await self.async_step_reconfigure()
            name, data, errors = _clean_period(self.hass, user_input)
            if not errors:
                data[CONF_INDIVIDUAL] = _keep_individual(self._period, data)
                self._name, self._period = name, data
                return await self._individual_done()
        else:
            user_input = {CONF_NAME: self._name, **self._period}
        return self.async_show_form(
            step_id="period",
            data_schema=self.add_suggested_values_to_schema(
                PERIOD_SCHEMA.extend(GO_BACK), user_input
            ),
            errors=errors,
        )

    async def _individual_back(self) -> SubentryFlowResult:
        if self.source == SOURCE_USER:
            return self._show_user(
                {CONF_NAME: self._name, **self._period, CONF_CUSTOMIZE: True}
            )
        return await self.async_step_reconfigure()

    async def _individual_done(self) -> SubentryFlowResult:
        """Save."""
        if self.source == SOURCE_USER:
            return self.async_create_entry(title=self._name, data=self._period)
        self.hass.config_entries.async_update_subentry(
            self._get_entry(),
            self._get_reconfigure_subentry(),
            title=self._name,
            data=self._period,
        )
        self._saved = True
        return await self.async_step_reconfigure()


class DynamicOptionsFlow(_NightMode, OptionsFlow):
    """Change everything that is not a period. Every screen returns to the menu."""

    _night_back = "init"
    _saved = False

    @property
    def _current(self) -> dict[str, Any]:
        return {**DEFAULT_OPTIONS, **self.config_entry.options}

    async def _save(self, changes: dict[str, Any]) -> ConfigFlowResult:
        self.hass.config_entries.async_update_entry(
            self.config_entry, options={**self._current, **changes}
        )
        self._saved = True
        return await self.async_step_init()

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose what to change."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["night", "manual", "lumens", "prepare", "done"],
            description_placeholders={"status": SAVED if self._saved else ""},
        )

    async def async_step_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Close. Changes are already saved."""
        return self.async_create_entry(data=self._current)

    def _night_current(self) -> dict[str, Any]:
        return self._current

    async def _night_done(self, changes: dict[str, Any]) -> ConfigFlowResult:
        return await self._save(changes)

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose what happens with manual changes."""
        keep = self._current[CONF_KEEP_MANUAL]
        return self.async_show_menu(
            step_id="manual",
            menu_options=["manual_keep", "manual_ignore", "init"],
            description_placeholders={
                "current": "Leave the light alone" if keep else "Keep adjusting it"
            },
        )

    async def async_step_manual_ignore(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Keep adjusting: nothing else to ask."""
        return await self._save({CONF_KEEP_MANUAL: False})

    async def async_step_manual_keep(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Leave the light alone, until when?"""
        if user_input is not None:
            if _go_back(user_input):
                return await self.async_step_manual()
            return await self._save({CONF_KEEP_MANUAL: True, **user_input})
        return self.async_show_form(
            step_id="manual_keep",
            data_schema=self.add_suggested_values_to_schema(
                MANUAL_SCHEMA.extend(GO_BACK), self._current
            ),
        )

    async def async_step_lumens(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the lumens of each light."""
        lights = sorted(
            {
                light
                for subentry in self.config_entry.subentries.values()
                if subentry.subentry_type == SUBENTRY_PERIOD
                for light in subentry.data[CONF_LIGHTS]
            }
        )
        fields = _light_fields(self.hass, lights)
        if user_input is not None:
            if _go_back(user_input):
                return await self.async_step_init()
            return await self._save(_clean_lumens(fields, user_input))
        return self.async_show_form(
            step_id="lumens", data_schema=_lumens_schema(fields, self._current)
        )

    def _preparable(self) -> dict[str, str]:
        """Return the lights that can be set while they are off, with their name."""
        lights = {
            light
            for subentry in self.config_entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_PERIOD
            for light in subentry.data[CONF_LIGHTS]
            if async_find_topic(self.hass, light)
        }
        # Keep what was chosen, also if Zigbee2MQTT is not running right now
        lights.update(self._current[CONF_PREPARE])
        fields = _light_fields(self.hass, sorted(lights))
        return {light: field for field, light in fields.items()}

    async def async_step_prepare(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose which lights to set while they are off."""
        chosen = self._current[CONF_PREPARE]
        if self._current[CONF_PREPARE_ALL]:
            current = "All lights"
        elif not self._preparable():
            return await self.async_step_prepare_none()
        else:
            current = f"{len(chosen)} chosen" if chosen else "None"
        return self.async_show_menu(
            step_id="prepare",
            menu_options=["prepare_all", "prepare_choose", "prepare_off", "init"],
            description_placeholders={"current": current},
        )

    async def async_step_prepare_all(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """All lights, also ones that are added later."""
        return await self._save({CONF_PREPARE_ALL: True, CONF_PREPARE: []})

    async def async_step_prepare_off(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """No lights."""
        return await self._save({CONF_PREPARE_ALL: False, CONF_PREPARE: []})

    async def async_step_prepare_choose(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Tick each light."""
        if user_input is not None:
            if _go_back(user_input):
                return await self.async_step_prepare()
            return await self._save(
                {
                    CONF_PREPARE_ALL: False,
                    CONF_PREPARE: user_input.get(CONF_PREPARE, []),
                }
            )
        lights = self._preparable()
        if not lights:
            return await self.async_step_prepare_none()
        chosen = (
            list(lights)
            if self._current[CONF_PREPARE_ALL]
            else self._current[CONF_PREPARE]
        )
        schema = vol.Schema(
            {
                vol.Optional(CONF_PREPARE): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=light, label=name)
                            for light, name in lights.items()
                        ],
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                **GO_BACK,
            }
        )
        return self.async_show_form(
            step_id="prepare_choose",
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_PREPARE: chosen}
            ),
        )

    async def async_step_prepare_none(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """There is nothing to choose from."""
        return self.async_show_menu(step_id="prepare_none", menu_options=["init"])
