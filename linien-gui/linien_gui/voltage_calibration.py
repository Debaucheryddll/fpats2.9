# This file is part of Linien and based on redpid.
#
# Copyright (C) 2016-2024 Linien Authors (https://github.com/linien-org/linien#license)
#
# Linien is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

import numpy as np

ERROR_SIGNAL_COUNTS_PER_UNIT = 1 << 10

# Display-only calibration. Protocol values, thresholds, and logs remain counts.
# Keep A/B independent so scope/source measurements can replace these defaults.
DAC_A_RAW_COUNTS_PER_VPP = 4096.0
DAC_B_RAW_COUNTS_PER_VPP = 4096.0
ADC_A_RESTORED_COUNTS_PER_VPP = 4096.0
ADC_B_RESTORED_COUNTS_PER_VPP = 4096.0
ADC_A_RESTORED_COUNTS_OFFSET = 0.0
ADC_B_RESTORED_COUNTS_OFFSET = 0.0


def dac_raw_counts_to_estimated_vpp(counts, channel):
    slope = DAC_A_RAW_COUNTS_PER_VPP if channel == "A" else DAC_B_RAW_COUNTS_PER_VPP
    return float(counts) / slope


def adc_restored_counts_to_calibrated_vpp(counts, channel):
    if channel == "A":
        slope = ADC_A_RESTORED_COUNTS_PER_VPP
        offset = ADC_A_RESTORED_COUNTS_OFFSET
    else:
        slope = ADC_B_RESTORED_COUNTS_PER_VPP
        offset = ADC_B_RESTORED_COUNTS_OFFSET
    return max(0.0, (float(counts) - offset) / slope)


def adc_restored_series_to_calibrated_vpp(counts, channel):
    """Vectorized display-only calibration for a complete Scope amplitude frame."""

    if channel == "A":
        slope = ADC_A_RESTORED_COUNTS_PER_VPP
        offset = ADC_A_RESTORED_COUNTS_OFFSET
    else:
        slope = ADC_B_RESTORED_COUNTS_PER_VPP
        offset = ADC_B_RESTORED_COUNTS_OFFSET
    return np.maximum(0.0, (np.asarray(counts, dtype=np.float64) - offset) / slope)
