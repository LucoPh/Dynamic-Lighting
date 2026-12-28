"""Work out what a light should be doing at a given moment."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from .const import (
    CONF_BRIGHTNESS_END,
    CONF_BRIGHTNESS_START,
    CONF_END,
    CONF_INDIVIDUAL,
    CONF_KELVIN_END,
    CONF_KELVIN_START,
    CONF_LIGHTS,
    CONF_START,
)

DAY = 86400


def seconds(value: str | time | datetime) -> int:
    """Return the seconds since midnight on the clock."""
    if isinstance(value, str):
        parsed = dt_util.parse_time(value)
        if parsed is None:
            raise ValueError(f"Invalid time: {value}")
        value = parsed
    return value.hour * 3600 + value.minute * 60 + value.second


def in_window(now: datetime, start: str, end: str) -> bool:
    """Return if now is in a daily window. Equal times mean the whole day."""
    begin = seconds(start)
    length = (seconds(end) - begin) % DAY or DAY
    return (seconds(now) - begin) % DAY < length


def last_occurrence(now: datetime, at: str) -> datetime:
    """Return the most recent moment the clock showed this time."""
    parsed = dt_util.parse_time(at)
    assert parsed is not None
    moment = datetime.combine(now.date(), parsed, tzinfo=now.tzinfo)
    if moment > now:
        moment = datetime.combine(
            now.date() - timedelta(days=1), parsed, tzinfo=now.tzinfo
        )
    return moment


def clock(value: int) -> str:
    """Return seconds since midnight as a time."""
    value %= DAY
    return f"{value // 3600:02}:{value // 60 % 60:02}:{value % 60:02}"


def day_start(starts: Iterable[str]) -> str:
    """Return when the day starts: the first period that starts in the morning."""
    morning = [x for x in map(seconds, starts) if 3 * 3600 <= x < 12 * 3600]
    return clock(min(morning, default=6 * 3600))


@dataclass(frozen=True)
class Values:
    """Brightness and color temperature, at the start and at the end."""

    brightness: tuple[float, float]
    kelvin: tuple[float, float]

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Values:
        """Create from stored settings."""
        return cls(
            (data[CONF_BRIGHTNESS_START], data[CONF_BRIGHTNESS_END]),
            (data[CONF_KELVIN_START], data[CONF_KELVIN_END]),
        )


@dataclass(frozen=True)
class Period:
    """A part of the day in which lights move from one setting to another."""

    name: str
    lights: tuple[str, ...]
    start: int
    duration: int
    shared: Values
    individual: Mapping[str, Values]

    @classmethod
    def from_data(cls, name: str, data: Mapping[str, Any]) -> Period:
        """Create a period from stored settings."""
        start = seconds(data[CONF_START])
        return cls(
            name=name,
            lights=tuple(data[CONF_LIGHTS]),
            start=start,
            duration=(seconds(data[CONF_END]) - start) % DAY,
            shared=Values.from_data(data),
            individual={
                light: Values.from_data({**data, **values})
                for light, values in data.get(CONF_INDIVIDUAL, {}).items()
            },
        )

    def elapsed(self, now: datetime) -> int:
        """Return the seconds since this period last started."""
        return (seconds(now) - self.start) % DAY

    def values(self, light: str, now: datetime) -> tuple[float, float, bool]:
        """Return brightness, color temperature and if the end is reached.

        After its end time a period keeps its end values until another one starts.
        """
        elapsed = self.elapsed(now)
        done = elapsed >= self.duration
        progress = 1 if done else elapsed / self.duration
        values = self.individual.get(light, self.shared)
        brightness, kelvin = values.brightness, values.kelvin
        return (
            brightness[0] + (brightness[1] - brightness[0]) * progress,
            kelvin[0] + (kelvin[1] - kelvin[0]) * progress,
            done,
        )


def active_period(periods: list[Period], light: str, now: datetime) -> Period | None:
    """Return the period that started most recently for this light."""
    candidates = [period for period in periods if light in period.lights]
    return min(candidates, key=lambda period: period.elapsed(now), default=None)
