"""Fuel endurance from the player's own observed distance and fuel mass."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math

from .frame_counter import newer


def fuel_number(value, *, minimum=None):
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return value if minimum is None or value >= minimum else None


@dataclass
class FuelConsumption:
    """One player's observations in one telemetry epoch, all distances in metres."""

    _frame: int | None = None
    _start_distance: float | None = None
    _start_kg: float | None = None
    _last_distance: float | None = None
    _last_kg: float | None = None
    _lap: int | None = None
    _at_line: deque = field(default_factory=lambda: deque(maxlen=4))

    def observe(self, *, frame, lap, position, distance, length, kg, clean):
        """Return absolute endurance and the mean kg/lap of three complete clean laps."""
        if type(frame) is not int or (self._frame is not None and not newer(frame, self._frame)):
            return None, None
        self._frame = frame
        if (fuel_number(kg, minimum=0) is None or fuel_number(distance) is None
                or fuel_number(position) is None or fuel_number(length) is None or length <= 0
                or type(lap) is not int or lap < 1):
            self._last_distance = None
            self._at_line.clear()
            return None, None

        if (self._last_distance is None or distance < self._last_distance
                or lap < self._lap or kg > self._last_kg):
            self._start_distance, self._start_kg = distance, kg
            self._at_line.clear()
        elif not clean:
            self._at_line.clear()
        elif self._lap != lap:
            step = distance - self._last_distance
            # Only interpolate a crossing bracketed by nearby samples on either side.
            if lap == self._lap + 1 and 0 < step <= 100 and 0 <= position <= step:
                crossing_kg = kg + (self._last_kg - kg) * position / step
                if self._at_line and crossing_kg >= self._at_line[-1]:
                    self._at_line.clear()
                self._at_line.append(crossing_kg)
            else:
                self._at_line.clear()

        self._lap, self._last_distance, self._last_kg = lap, distance, kg
        driven_laps = (distance - self._start_distance) / length
        used = self._start_kg - kg
        endurance = kg * driven_laps / used if driven_laps >= 1 and used > 0 else None
        recent_burn = (self._at_line[0] - self._at_line[-1]) / 3 if len(self._at_line) == 4 else None
        return endurance, recent_burn
