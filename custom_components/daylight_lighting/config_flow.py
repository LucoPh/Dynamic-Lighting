"""Forms for setting up and changing Daylight Lighting."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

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
from homeassistant.helpers import selector

from .const import (
    CONF_ADD_ANOTHER,
    CONF_ANOTHER_LIGHT,
    CONF_BRIGHTNESS_END,
    CONF_BRIGHTNESS_MARGIN,
    CONF_BRIGHTNESS_START,
    CONF_CUSTOMIZE,
    CONF_DIMMING_CURVE,
    CONF_END,
    CONF_INDIVIDUAL,
    CONF_KEEP_MANUAL,
    CONF_KELVIN_END,
    CONF_KELVIN_MARGIN,
    CONF_KELVIN_START,
    CONF_LIGHT,
    CONF_LIGHTS,
    CONF_LUMENS,
    CONF_NAME,
    CONF_NIGHT_BRIGHTNESS,
    CONF_NIGHT_END,
    CONF_NIGHT_KELVIN,
    CONF_NIGHT_MODE,
    CONF_NIGHT_START,
    CONF_NIGHT_TRIGGERS,
    CONF_OWN_VALUES,
    CONF_RESET_TIME,
    CONF_START,
    DEFAULT_OPTIONS,
    DOMAIN,
    NIGHT_ALWAYS,
    NIGHT_OFF,
    NIGHT_SIGNAL,
    SUBENTRY_PERIOD,
)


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

VALUES = {
    vol.Required(CONF_BRIGHTNESS_START): PERCENT,
    vol.Required(CONF_BRIGHTNESS_END): PERCENT,
    vol.Required(CONF_KELVIN_START): KELVIN,
    vol.Required(CONF_KELVIN_END): KELVIN,
}
VALUE_KEYS = [str(key) for key in VALUES]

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
LIGHT_VALUES_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_OWN_VALUES): selector.BooleanSelector(),
        **VALUES,
        vol.Required(CONF_ANOTHER_LIGHT): selector.BooleanSelector(),
    }
)
SETUP_PERIOD_SCHEMA = ADD_PERIOD_SCHEMA.extend(
    {vol.Required(CONF_ADD_ANOTHER): selector.BooleanSelector()}
)
NIGHT_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NIGHT_MODE): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[NIGHT_SIGNAL, NIGHT_ALWAYS, NIGHT_OFF],
                translation_key="night_mode",
                mode=selector.SelectSelectorMode.LIST,
            )
        ),
        vol.Required(CONF_NIGHT_START): TIME,
        vol.Required(CONF_NIGHT_END): TIME,
        vol.Required(CONF_NIGHT_BRIGHTNESS): PERCENT,
        vol.Required(CONF_NIGHT_KELVIN): KELVIN,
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
        vol.Required(CONF_KEEP_MANUAL): selector.BooleanSelector(),
        vol.Required(CONF_RESET_TIME): TIME,
        vol.Required(CONF_BRIGHTNESS_MARGIN): _number(1, 20, 1, "%"),
        vol.Required(CONF_KELVIN_MARGIN): _number(50, 500, 50, "K"),
    }
)

FIRST_PERIOD = {
    CONF_NAME: "Day",
    CONF_START: "06:00:00",
    CONF_END: "18:00:00",
    CONF_BRIGHTNESS_START: 100,
    CONF_BRIGHTNESS_END: 100,
    CONF_KELVIN_START: 4500,
    CONF_KELVIN_END: 4500,
}
SECOND_PERIOD = {
    CONF_NAME: "Evening",
    CONF_START: "18:00:00",
    CONF_END: "22:00:00",
    CONF_BRIGHTNESS_START: 100,
    CONF_BRIGHTNESS_END: 30,
    CONF_KELVIN_START: 4500,
    CONF_KELVIN_END: 2200,
}


def _next_period(previous: Mapping[str, Any] | None) -> dict[str, Any]:
    """Suggest a period that carries on where the previous one ended."""
    if previous is None:
        return {**FIRST_PERIOD, CONF_CUSTOMIZE: False}
    return {
        CONF_CUSTOMIZE: False,
        CONF_LIGHTS: previous[CONF_LIGHTS],
        CONF_START: previous[CONF_END],
        CONF_BRIGHTNESS_START: previous[CONF_BRIGHTNESS_END],
        CONF_BRIGHTNESS_END: previous[CONF_BRIGHTNESS_END],
        CONF_KELVIN_START: previous[CONF_KELVIN_END],
        CONF_KELVIN_END: previous[CONF_KELVIN_END],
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
    data.pop(CONF_ADD_ANOTHER, None)
    data.pop(CONF_CUSTOMIZE, None)
    name = data.pop(CONF_NAME).strip()
    data[CONF_LIGHTS] = _individual_lights(hass, data[CONF_LIGHTS])
    errors = {}
    if not name:
        errors[CONF_NAME] = "no_name"
    if not data[CONF_LIGHTS]:
        errors[CONF_LIGHTS] = "no_lights"
    return name, data, errors


def _lumens_fields(hass: HomeAssistant, lights: list[str]) -> dict[str, str]:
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
    schema[
        vol.Required(CONF_DIMMING_CURVE, default=current[CONF_DIMMING_CURVE])
    ] = _number(1, 4, 0.1)
    return vol.Schema(schema)


def _clean_lumens(fields: dict[str, str], user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_LUMENS: {
            light: user_input[field]
            for field, light in fields.items()
            if user_input.get(field)
        },
        CONF_DIMMING_CURVE: user_input[CONF_DIMMING_CURVE],
    }


class _IndividualLights:
    """Forms that give a light its own values within a period.

    Used while adding a period and while changing one, so it works on
    self._period and calls _individual_done at the end.
    """

    _period: dict[str, Any]
    _light: str

    async def _individual_done(self) -> Any:
        raise NotImplementedError

    def _light_name(self, light: str) -> str:
        state = self.hass.states.get(light)
        return state.name if state else light

    async def async_step_light(self, user_input: dict[str, Any] | None = None) -> Any:
        """Choose a light."""
        if user_input is not None:
            self._light = user_input[CONF_LIGHT]
            return await self.async_step_light_values()
        individual = self._period.get(CONF_INDIVIDUAL, {})
        return self.async_show_form(
            step_id="light",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LIGHT): selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            include_entities=self._period[CONF_LIGHTS]
                        )
                    )
                }
            ),
            description_placeholders={
                "individual": ", ".join(map(self._light_name, individual)) or "-"
            },
        )

    async def async_step_light_values(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Set the values of the chosen light."""
        individual = dict(self._period.get(CONF_INDIVIDUAL, {}))
        if user_input is not None:
            individual.pop(self._light, None)
            if user_input[CONF_OWN_VALUES]:
                individual[self._light] = {x: user_input[x] for x in VALUE_KEYS}
            self._period = {**self._period, CONF_INDIVIDUAL: individual}
            if user_input[CONF_ANOTHER_LIGHT]:
                return await self.async_step_light()
            return await self._individual_done()
        values = individual.get(self._light, self._period)
        return self.async_show_form(
            step_id="light_values",
            data_schema=self.add_suggested_values_to_schema(
                LIGHT_VALUES_SCHEMA,
                {
                    CONF_OWN_VALUES: True,
                    **{x: values[x] for x in VALUE_KEYS},
                    CONF_ANOTHER_LIGHT: False,
                },
            ),
            description_placeholders={"light": self._light_name(self._light)},
        )


class DaylightConfigFlow(_IndividualLights, ConfigFlow, domain=DOMAIN):
    """First setup: periods, then night mode, then bulbs."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        self._periods: list[ConfigSubentryData] = []
        self._options: dict[str, Any] = {}
        self._name = ""
        self._add_another = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the form for later changes."""
        return DaylightOptionsFlow()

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
        """Start with the first period."""
        return await self.async_step_period()

    async def async_step_period(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a period, as often as wanted."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name, data, errors = _clean_period(self.hass, user_input)
            if not errors:
                self._name, self._period = name, data
                self._add_another = user_input[CONF_ADD_ANOTHER]
                if user_input[CONF_CUSTOMIZE]:
                    return await self.async_step_light()
                return await self._individual_done()

        if user_input is None:
            previous = self._periods[-1]["data"] if self._periods else None
            user_input = _next_period(previous)
            if len(self._periods) == 1:
                user_input.update(SECOND_PERIOD)
            user_input[CONF_ADD_ANOTHER] = not self._periods
        return self.async_show_form(
            step_id="period",
            data_schema=self.add_suggested_values_to_schema(
                SETUP_PERIOD_SCHEMA, user_input
            ),
            errors=errors,
            description_placeholders={
                "added": ", ".join(x["title"] for x in self._periods) or "-"
            },
        )

    async def _individual_done(self) -> ConfigFlowResult:
        """Keep the period and continue."""
        self._periods.append(
            ConfigSubentryData(
                data=self._period,
                subentry_type=SUBENTRY_PERIOD,
                title=self._name,
                unique_id=None,
            )
        )
        if self._add_another:
            return await self.async_step_period()
        return await self.async_step_night()

    async def async_step_night(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for night mode."""
        if user_input is not None:
            self._options.update(user_input)
            return await self.async_step_lumens()
        start = self._periods[0]["data"][CONF_START]
        self._options[CONF_RESET_TIME] = start
        return self.async_show_form(
            step_id="night",
            data_schema=self.add_suggested_values_to_schema(
                NIGHT_SCHEMA, {**DEFAULT_OPTIONS, CONF_NIGHT_END: start}
            ),
        )

    async def async_step_lumens(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the lumens of each light."""
        lights = sorted({x for p in self._periods for x in p["data"][CONF_LIGHTS]})
        fields = _lumens_fields(self.hass, lights)
        if user_input is not None:
            return self.async_create_entry(
                title="Daylight Lighting",
                data={},
                options={
                    **DEFAULT_OPTIONS,
                    **self._options,
                    **_clean_lumens(fields, user_input),
                },
                subentries=self._periods,
            )
        return self.async_show_form(
            step_id="lumens", data_schema=_lumens_schema(fields, DEFAULT_OPTIONS)
        )


class PeriodSubentryFlow(_IndividualLights, ConfigSubentryFlow):
    """Add or change a period."""

    _name = ""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a period."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name, data, errors = _clean_period(self.hass, user_input)
            if not errors:
                self._name, self._period = name, data
                if user_input[CONF_CUSTOMIZE]:
                    return await self.async_step_light()
                return await self._individual_done()
        else:
            periods = [
                subentry.data
                for subentry in self._get_entry().subentries.values()
                if subentry.subentry_type == SUBENTRY_PERIOD
            ]
            user_input = _next_period(periods[-1] if periods else None)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                ADD_PERIOD_SCHEMA, user_input
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose what to change."""
        subentry = self._get_reconfigure_subentry()
        self._name, self._period = subentry.title, dict(subentry.data)
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["period", "light"]
        )

    async def async_step_period(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change the period itself."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name, data, errors = _clean_period(self.hass, user_input)
            if not errors:
                individual = self._period.get(CONF_INDIVIDUAL, {})
                data[CONF_INDIVIDUAL] = {
                    light: values
                    for light, values in individual.items()
                    if light in data[CONF_LIGHTS]
                }
                self._name, self._period = name, data
                return await self._individual_done()
        else:
            user_input = {CONF_NAME: self._name, **self._period}
        return self.async_show_form(
            step_id="period",
            data_schema=self.add_suggested_values_to_schema(PERIOD_SCHEMA, user_input),
            errors=errors,
        )

    async def _individual_done(self) -> SubentryFlowResult:
        """Save."""
        if self.source == SOURCE_USER:
            return self.async_create_entry(title=self._name, data=self._period)
        return self.async_update_and_abort(
            self._get_entry(),
            self._get_reconfigure_subentry(),
            title=self._name,
            data=self._period,
        )


class DaylightOptionsFlow(OptionsFlow):
    """Change everything that is not a period."""

    @property
    def _current(self) -> dict[str, Any]:
        return {**DEFAULT_OPTIONS, **self.config_entry.options}

    def _save(self, changes: dict[str, Any]) -> ConfigFlowResult:
        return self.async_create_entry(data={**self._current, **changes})

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose what to change."""
        return self.async_show_menu(
            step_id="init", menu_options=["night", "manual", "lumens"]
        )

    async def async_step_night(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change night mode."""
        if user_input is not None:
            return self._save({CONF_NIGHT_TRIGGERS: [], **user_input})
        return self.async_show_form(
            step_id="night",
            data_schema=self.add_suggested_values_to_schema(
                NIGHT_SCHEMA, self._current
            ),
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change what happens with manual changes."""
        if user_input is not None:
            return self._save(user_input)
        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(
                MANUAL_SCHEMA, self._current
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
        fields = _lumens_fields(self.hass, lights)
        if user_input is not None:
            return self._save(_clean_lumens(fields, user_input))
        return self.async_show_form(
            step_id="lumens", data_schema=_lumens_schema(fields, self._current)
        )
