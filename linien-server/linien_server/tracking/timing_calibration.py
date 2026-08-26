"""Timing-discriminator calibration for the measured A/B error signal.

This module is deliberately independent from the live TPFC tracker so the
error-to-time mapping can be validated without changing the Kalman, FPGA, PID,
or closed-loop control paths.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike


@dataclass(frozen=True)
class TimingCalibrationProfile:
    """Versioned polynomial calibration metadata.

    The forward polynomial is expressed in ascending powers of
    ``u = time_offset_fs / time_scale_fs``.  The constant coefficient is fixed
    to zero so the measured error-signal zero crossing is also the timing zero.
    """

    calibration_id: str
    source_data: str
    scan_speed_ps_per_s: float
    time_limit_fs: float
    time_scale_fs: float
    coefficients_u1_to_un: tuple[float, ...]
    fit_r_squared: float
    fit_rmse_error: float


PMF_20260703_V1 = TimingCalibrationProfile(
    calibration_id="pmf_20260703_v1",
    source_data="amplitude_ab_samples_20260703_082433_795714.csv",
    scan_speed_ps_per_s=0.01,
    time_limit_fs=110.0,
    time_scale_fs=110.0,
    coefficients_u1_to_un=(
        -0.9119731895820574,
        0.017509451360817805,
        0.055004875073965405,
        -0.14716865515232144,
        -0.017716978883735784,
        0.10894402502858846,
        0.03977211477321899,
    ),
    fit_r_squared=0.9999940827215114,
    fit_rmse_error=0.0012335424734294823,
)


# The 2026-08-26 contiguous capture gives a positive central discriminator
# slope dE/dt = 1.5069 / ps.  With E=0 defined as zero timing offset, E=+/-1
# therefore maps to +/-663.6140 fs (a total span of 1.32723 ps).
SCOPE_20260826_LINEAR_V1 = TimingCalibrationProfile(
    calibration_id="scope_20260826_linear_v1",
    source_data="scope_contiguous_81920_20260826_151752_299073.csv",
    scan_speed_ps_per_s=0.0,
    time_limit_fs=1_000.0 / 1.5069,
    time_scale_fs=1_000.0,
    coefficients_u1_to_un=(1.5069,),
    fit_r_squared=0.9999930717240394,
    fit_rmse_error=0.0007541017638931155,
)


DEFAULT_TIMING_CALIBRATION_PROFILE = SCOPE_20260826_LINEAR_V1


@dataclass(frozen=True)
class TimingCalibrationResult:
    """Result of calibrating one normalized error-signal sample."""

    time_offset_fs: float
    valid: bool
    reason: str


class TimingCalibration:
    """Invert a strictly monotonic timing-discriminator polynomial.

    A dense lookup table is generated once during initialization.  Runtime
    conversion then uses monotonic interpolation instead of repeatedly solving
    a seventh-order polynomial.
    """

    def __init__(
        self,
        profile: TimingCalibrationProfile = DEFAULT_TIMING_CALIBRATION_PROFILE,
        lut_points: int = 22_001,
    ) -> None:
        if profile.time_limit_fs <= 0:
            raise ValueError("time_limit_fs must be positive")
        if profile.time_scale_fs <= 0:
            raise ValueError("time_scale_fs must be positive")
        if not profile.coefficients_u1_to_un:
            raise ValueError("at least one polynomial coefficient is required")
        if lut_points < 3:
            raise ValueError("lut_points must be at least 3")

        self.profile = profile
        self.time_axis_fs = np.linspace(
            -profile.time_limit_fs,
            profile.time_limit_fs,
            lut_points,
            dtype=float,
        )
        error_values = np.asarray(
            self.time_to_error(self.time_axis_fs),
            dtype=float,
        )

        differences = np.diff(error_values)
        if np.all(differences > 0):
            self.error_axis = error_values.copy()
            self.inverse_time_axis_fs = self.time_axis_fs.copy()
        elif np.all(differences < 0):
            self.error_axis = error_values[::-1].copy()
            self.inverse_time_axis_fs = self.time_axis_fs[::-1].copy()
        else:
            raise ValueError(
                "calibration polynomial must be strictly monotonic over "
                "the configured timing range"
            )

        # np.interp requires an ascending independent axis.  The branch above
        # preserves positive-slope profiles and reverses negative-slope ones.
        self.min_error = float(self.error_axis[0])
        self.max_error = float(self.error_axis[-1])

    @property
    def zero_slope_per_fs(self) -> float:
        """Return dE/dt at the timing zero, in inverse femtoseconds."""

        return (
            self.profile.coefficients_u1_to_un[0]
            / self.profile.time_scale_fs
        )

    @property
    def zero_slope_per_ps(self) -> float:
        """Return dE/dt at the timing zero, in inverse picoseconds."""

        return self.zero_slope_per_fs * 1_000.0

    def time_to_error(self, time_offset_fs: ArrayLike) -> float | np.ndarray:
        """Evaluate the forward calibration inside its validated timing range."""

        values = np.asarray(time_offset_fs, dtype=float)
        is_scalar = values.ndim == 0
        flat = values.reshape(-1)
        limit = self.profile.time_limit_fs

        if not np.all(np.isfinite(flat)):
            raise ValueError("time offsets must be finite")
        if np.any(flat < -limit) or np.any(flat > limit):
            raise ValueError(
                f"time offsets must be within [-{limit}, +{limit}] fs"
            )

        normalized_time = flat / self.profile.time_scale_fs
        coefficients = (0.0, *self.profile.coefficients_u1_to_un)
        error = np.polynomial.polynomial.polyval(
            normalized_time,
            coefficients,
        ).reshape(values.shape)
        if is_scalar:
            return float(error)
        return error

    def calibrate(self, error: float) -> TimingCalibrationResult:
        """Convert one normalized error sample to femtoseconds.

        Out-of-range and non-finite values are explicitly marked invalid and
        are not silently clipped to the timing boundaries.
        """

        value = float(error)
        if not isfinite(value):
            return TimingCalibrationResult(
                time_offset_fs=float("nan"),
                valid=False,
                reason="non_finite",
            )
        if value < self.min_error or value > self.max_error:
            return TimingCalibrationResult(
                time_offset_fs=float("nan"),
                valid=False,
                reason="out_of_range",
            )

        time_offset_fs = float(
            np.interp(value, self.error_axis, self.inverse_time_axis_fs)
        )
        return TimingCalibrationResult(
            time_offset_fs=time_offset_fs,
            valid=True,
            reason="valid",
        )

    def calibrate_many(
        self,
        errors: ArrayLike,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Vectorized conversion returning timing values and a validity mask."""

        values = np.asarray(errors, dtype=float)
        flat = values.reshape(-1)
        valid = (
            np.isfinite(flat)
            & (flat >= self.min_error)
            & (flat <= self.max_error)
        )
        time_offsets = np.full(flat.shape, np.nan, dtype=float)
        time_offsets[valid] = np.interp(
            flat[valid],
            self.error_axis,
            self.inverse_time_axis_fs,
        )
        return time_offsets.reshape(values.shape), valid.reshape(values.shape)
