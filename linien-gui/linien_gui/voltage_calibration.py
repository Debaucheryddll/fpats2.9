# This file is part of Linien and based on redpid.
#
# Copyright (C) 2016-2024 Linien Authors (https://github.com/linien-org/linien#license)
#
# Linien is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

from linien_common.common import (
    SINE_SOURCE_COUNTS_PER_VPP,
    sine_source_raw_to_vpp,
    sine_source_vpp_to_raw,
)


# Scope measurements for the old GUI settings were:
#   0.6 Vpp -> 0.769 Vpp
#   0.8 Vpp -> 1.08 Vpp
#   1.6 Vpp -> 2.10 Vpp
# A least-squares fit through the origin gives an output gain of
# 1.3161235955 relative to the old 4095.75 counts/Vpp conversion.
# The prior 3670 counts/V amplitude calibration used the uncorrected sine-source
# setting. Convert it to actual scope volts using the same measured output gain.
AMPLITUDE_COUNTS_PER_VOLT = 2788.491911042814
AMPLITUDE_DISPLAY_FLOOR_VOLTS = 0.001
ERROR_SIGNAL_COUNTS_PER_UNIT = 1 << 10
