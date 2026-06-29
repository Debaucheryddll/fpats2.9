from numbers import Number

INVALID_POWER = -1000
POWER_DISPLAY_SCALE_A = 1
POWER_DISPLAY_SCALE_B = 1
POWER_PLOT_SCALE = 10.0
ADC_FULL_SCALE_PEAK_VOLTS = 1.0
ADC_FULL_SCALE_COUNTS = 8192
POWER_LOAD_OHMS = 50.0

# The FPGA power value is approximately M_iq_counts**2 / 32768. For a sine
# signal, Vrms_counts is sqrt(2) * M_iq_counts.
POWER_DISPLAY_TO_MW = (
    32768
    * 2
    * (ADC_FULL_SCALE_PEAK_VOLTS / ADC_FULL_SCALE_COUNTS) ** 2
    / POWER_LOAD_OHMS
    * 1000
)


def scale_power_for_display(value: float, channel: str) -> float:
    if isinstance(value, Number) and value == INVALID_POWER:
        return value
    scale = POWER_DISPLAY_SCALE_B if channel.lower() == "b" else POWER_DISPLAY_SCALE_A
    return value * scale


def scale_power_for_curve(value: float, channel: str) -> float:
    return scale_power_for_display(value, channel) * POWER_PLOT_SCALE


def display_power_to_mw(value: float) -> float:
    if isinstance(value, Number) and value == INVALID_POWER:
        return value
    return value * POWER_DISPLAY_TO_MW
