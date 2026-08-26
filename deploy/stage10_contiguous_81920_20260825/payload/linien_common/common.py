# This file is part of Linien and based on redpid.
#
# Copyright (C) 2016-2024 Linien Authors (https://github.com/linien-org/linien#license)
#
# Linien is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Linien is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Linien.  If not, see <http://www.gnu.org/licenses/>.


"""This file contains stuff that is required by the server as well as the client."""

from enum import IntEnum
from typing import Dict, Iterable, Tuple

import numpy as np

# DDS phase-increment units for a 32-bit accumulator clocked at 125 MHz.
#
# frequency_hz = phase_inc * 125e6 / 2**32
# => phase_inc_per_hz = 2**32 / 125e6
# => phase_inc_per_mhz = 2**32 / 125
Hz = (1 << 32) / 125_000_000
MHz = (1 << 32) / 125
Vpp = ((1 << 14) - 1) / 4
# FPGA-native reset value for both 14-bit sine-source amplitude registers.
# This is deliberately expressed only in raw counts; voltage calibration belongs
# to an external measurement procedure, not to the control/data protocol.
SINE_SOURCE_DEFAULT_AMPLITUDE_RAW = 4096
# conversion of bits to V
ANALOG_OUT_V = 1.8 / ((2**15) - 1)


DECIMATION = 8
SCOPE_CLOCK_HZ = 125_000_000
SCOPE_BUFFER_POINTS = 16384
DISPLAY_FRAME_POINTS = 16384
RAW_PSD_POINTS = 16384
CONTIGUOUS_CAPTURE_POINTS = 81920
ERROR_SIGNAL_Q10_FRACTIONAL_BITS = 10

# Backward-compatible names used by the existing GUI and raw/PSD path.  Their
# values now describe the physical Scope depth and the normal display frame
# independently instead of deriving one from the other.
MAX_N_POINTS = SCOPE_BUFFER_POINTS
N_POINTS = DISPLAY_FRAME_POINTS


class FilterType(IntEnum):
    LOW_PASS = 0
    HIGH_PASS = 1


class OutputChannel(IntEnum):
    FAST_OUT1 = 0
    FAST_OUT2 = 1
    ANALOG_OUT0 = 2




class PSDAlgorithm(IntEnum):
    WELCH = 0
    LPSD = 1


def convert_channel_mixing_value(value: int) -> Tuple[int, int]:
    if value <= 0:
        a_value = 128
        b_value = 128 + value
    else:
        a_value = 127 - value
        b_value = 128

    return a_value, b_value


def combine_error_signal(
    error_signals: tuple[Iterable[int], Iterable[int]],
    dual_channel: bool,
    channel_mixing: int,
    combined_offset: int,
    chain_factor_width: int = 8,
) -> np.ndarray:
    if not dual_channel:
        signal = error_signals[0]
    else:
        a_factor, b_factor = convert_channel_mixing_value(channel_mixing)

        signal = [
            (a_factor * a + b_factor * b) >> chain_factor_width
            for a, b in zip(*error_signals)
        ]

    return np.array([v + combined_offset for v in signal])


def check_plot_data(plot_data: Dict[str, np.ndarray]) -> bool:

    if "error_signal" not in plot_data:
        return False
    return True


def get_signal_strength_from_i_q(i, q):
    i = i.astype(np.int64)
    q = q.astype(np.int64)
    i_squared = i**2
    q_squared = q**2
    signal_strength = np.sqrt(i_squared + q_squared)
    return signal_strength
