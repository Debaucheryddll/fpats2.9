"""Validation and display scaling for semantic ScopeGen display frames."""

from typing import Any

import numpy as np
from linien_common.common import (
    DISPLAY_FRAME_POINTS,
    ERROR_SIGNAL_Q10_FRACTIONAL_BITS,
    SCOPE_CLOCK_HZ,
)


def prepare_scope_display_frame(frame: object) -> dict[str, Any]:
    """Validate one display frame and derive plot-ready arrays.

    The transported error samples are exact signed Q10 integers.  Only this GUI
    boundary converts them to represented decimal values.
    """

    if not isinstance(frame, dict):
        raise TypeError("Scope display payload must be a dictionary")
    metadata = frame.get("frame_metadata")
    if not isinstance(metadata, dict):
        raise ValueError("Scope display payload is missing frame_metadata")
    if metadata.get("frame_type") != "display":
        raise ValueError("Scope display payload has the wrong frame_type")
    if metadata.get("point_count") != DISPLAY_FRAME_POINTS:
        raise ValueError(
            f"Scope display frame must contain {DISPLAY_FRAME_POINTS} points"
        )
    if metadata.get("error_fractional_bits") != ERROR_SIGNAL_Q10_FRACTIONAL_BITS:
        raise ValueError("Scope display frame has an incompatible Q10 format")

    decimation = metadata.get("decimation")
    if isinstance(decimation, bool) or not isinstance(decimation, (int, np.integer)):
        raise ValueError("Scope display decimation must be a positive power of two")
    decimation = int(decimation)
    if decimation < 1 or decimation & (decimation - 1):
        raise ValueError("Scope display decimation must be a positive power of two")

    sample_interval_s = metadata.get("sample_interval_s")
    if isinstance(sample_interval_s, bool) or not isinstance(
        sample_interval_s, (int, float, np.integer, np.floating)
    ):
        raise ValueError("Scope display sample interval must be numeric")
    sample_interval_s = float(sample_interval_s)
    expected_interval_s = decimation / SCOPE_CLOCK_HZ
    if not np.isclose(sample_interval_s, expected_interval_s, rtol=1e-12, atol=0.0):
        raise ValueError("Scope display sample interval does not match decimation")

    arrays = {}
    for field in (
        "amplitude_signal_a",
        "amplitude_signal_b",
        "error_signal",
        "auxiliary_signal",
    ):
        values = np.asarray(frame.get(field))
        if values.ndim != 1 or len(values) != DISPLAY_FRAME_POINTS:
            raise ValueError(
                f"Scope display field {field} must contain "
                f"{DISPLAY_FRAME_POINTS} samples"
            )
        arrays[field] = values

    error_q10 = arrays["error_signal"]
    if not np.issubdtype(error_q10.dtype, np.integer):
        raise TypeError("Scope display error_signal must contain Q10 integers")
    if np.any(error_q10 < -(1 << 13)) or np.any(error_q10 > (1 << 13) - 1):
        raise ValueError("Scope display Q10 samples exceed signed 14-bit storage")

    amplitude_a = arrays["amplitude_signal_a"].astype(np.float64)
    amplitude_b = arrays["amplitude_signal_b"].astype(np.float64)
    if not np.all(np.isfinite(amplitude_a)) or not np.all(np.isfinite(amplitude_b)):
        raise ValueError("Scope display amplitude samples must be finite")
    if np.any(amplitude_a < 0) or np.any(amplitude_b < 0):
        raise ValueError("Scope display amplitude samples must be non-negative")

    return {
        "time_s": np.arange(DISPLAY_FRAME_POINTS, dtype=np.float64) * sample_interval_s,
        "amplitude_signal_a": amplitude_a,
        "amplitude_signal_b": amplitude_b,
        "error_signal": error_q10.astype(np.float64)
        / (1 << ERROR_SIGNAL_Q10_FRACTIONAL_BITS),
        "metadata": metadata,
    }
