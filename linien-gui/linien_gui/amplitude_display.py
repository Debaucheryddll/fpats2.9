# This file is part of Linien and based on redpid.
#
# Copyright (C) 2016-2024 Linien Authors (https://github.com/linien-org/linien#license)
#
# Linien is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

from math import isfinite
from typing import Any

from linien_gui.voltage_calibration import (
    AMPLITUDE_COUNTS_PER_VOLT,
    AMPLITUDE_DISPLAY_FLOOR_VOLTS,
)


def format_amplitude_value(value: Any) -> str:
    """Convert restored amplitude counts to a display-only voltage magnitude."""

    try:
        amplitude_counts = float(value)
    except (TypeError, ValueError):
        return "-"

    if not isfinite(amplitude_counts) or amplitude_counts < 0:
        return "-"
    amplitude_volts = amplitude_counts / AMPLITUDE_COUNTS_PER_VOLT
    if amplitude_volts < AMPLITUDE_DISPLAY_FLOOR_VOLTS:
        amplitude_volts = 0.0
    return f"{amplitude_volts:.3f}"
