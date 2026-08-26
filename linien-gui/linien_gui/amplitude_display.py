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

from linien_gui.voltage_calibration import adc_restored_counts_to_calibrated_vpp

def _valid_counts(value: Any):

    try:
        amplitude_counts = float(value)
    except (TypeError, ValueError):
        return None

    if not isfinite(amplitude_counts) or amplitude_counts < 0:
        return None
    return amplitude_counts


def format_amplitude_value(value: Any, channel: str) -> str:
    """Show authoritative restored counts and display-only calibrated input Vpp."""

    counts = _valid_counts(value)
    if counts is None:
        return "-"
    vpp = adc_restored_counts_to_calibrated_vpp(counts, channel)
    return f"{int(round(counts))} counts / {vpp:.3f} Vpp"


def format_amplitude_sum(value_a: Any, value_b: Any, fallback_sum: Any) -> str:
    """Show A+B counts and the sum of independently calibrated channel voltages."""

    counts_a = _valid_counts(value_a)
    counts_b = _valid_counts(value_b)
    counts_sum = _valid_counts(fallback_sum)
    if counts_a is None or counts_b is None:
        return "-" if counts_sum is None else f"{int(round(counts_sum))} counts"
    if counts_sum is None:
        counts_sum = counts_a + counts_b
    equivalent_vpp = (
        adc_restored_counts_to_calibrated_vpp(counts_a, "A")
        + adc_restored_counts_to_calibrated_vpp(counts_b, "B")
    )
    return f"{int(round(counts_sum))} counts / {equivalent_vpp:.3f} Vpp eq."
