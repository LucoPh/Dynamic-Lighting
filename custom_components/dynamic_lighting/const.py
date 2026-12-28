"""Constants for Dynamic Lighting."""

from homeassistant.const import Platform

DOMAIN = "dynamic_lighting"
NAME = "Dynamic Lighting"
OLD_DOMAIN = "daylight_lighting"  # before version 2, settings can be taken over
CONF_REPLACES = "replaces"
PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]

SUBENTRY_PERIOD = "period"

SERVICE_RESET_MANUAL = "reset_manual"

# Period
CONF_NAME = "name"
CONF_LIGHTS = "lights"
CONF_START = "start"
CONF_END = "end"
CONF_BRIGHTNESS_START = "brightness_start"
CONF_BRIGHTNESS_END = "brightness_end"
CONF_KELVIN_START = "kelvin_start"
CONF_KELVIN_END = "kelvin_end"
CONF_USE = "use"
CONF_CUSTOMIZE = "customize_lights"
CONF_GO_BACK = "go_back"

# Lights with their own values within a period
CONF_INDIVIDUAL = "individual"

# Night mode
CONF_NIGHT_MODE = "night_mode"
CONF_NIGHT_START = "night_start"
CONF_NIGHT_END = "night_end"
CONF_NIGHT_BRIGHTNESS = "night_brightness"
CONF_NIGHT_KELVIN = "night_kelvin"
CONF_NIGHT_TRIGGERS = "night_triggers"
NIGHT_OFF = "off"
NIGHT_ALWAYS = "always"
NIGHT_SIGNAL = "signal"

# Manual changes
CONF_KEEP_MANUAL = "keep_manual"
CONF_RESET_TIME = "reset_time"
CONF_BRIGHTNESS_MARGIN = "brightness_margin"
CONF_KELVIN_MARGIN = "kelvin_margin"

# Matching bulbs
CONF_LUMENS = "lumens"
CONF_DIMMING_CURVE = "dimming_curve"

# Lights to set while they are off
CONF_PREPARE = "prepare"
CONF_PREPARE_ALL = "prepare_all"

DEFAULT_OPTIONS = {
    CONF_NIGHT_MODE: NIGHT_SIGNAL,
    CONF_NIGHT_START: "20:00:00",
    CONF_NIGHT_END: "06:00:00",
    CONF_NIGHT_BRIGHTNESS: 10,
    CONF_NIGHT_KELVIN: 2200,
    CONF_NIGHT_TRIGGERS: [],
    CONF_KEEP_MANUAL: True,
    CONF_RESET_TIME: "06:00:00",
    CONF_BRIGHTNESS_MARGIN: 3,
    CONF_KELVIN_MARGIN: 100,
    CONF_LUMENS: {},
    CONF_DIMMING_CURVE: 2,
    CONF_PREPARE: [],
    CONF_PREPARE_ALL: False,
}

# Seconds
TRANSITION = 10
TRANSITION_TURNED_ON = 1
TRANSITION_RESET = 1
FADE_TO_OFF = 10  # a light that changes until it is off within this time was fading
SETTLE = 5  # time a light gets to report our own change, after the transition
NIGHT_HOLD = 10  # after the bedside button, wait for lights to go off

# Smallest step worth sending, so a bridge is not flooded with commands
STEP_BRIGHTNESS = 2
STEP_KELVIN = 50
# Lights that are off can do with bigger steps: they get the exact value when on
PREPARE_STEP_BRIGHTNESS = 5
PREPARE_STEP_KELVIN = 200
PREPARE_DELAY = 5  # after switching off, so that a fade to off can finish
PREPARE_ALLOW_DELAY = 2  # for the light to accept changes while it is off
