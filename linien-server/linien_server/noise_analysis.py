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

import logging
import pickle
import random
import string
from time import sleep, time

import numpy as np
from linien_common.common import (
    ERROR_SIGNAL_Q10_FRACTIONAL_BITS,
    PSDAlgorithm,
    RAW_PSD_POINTS,
    SCOPE_CLOCK_HZ,
)
from pylpsd import lpsd
from scipy import signal

from .parameters import Parameters

ALL_DECIMATIONS = list(range(32))
MAX_SCOPE_DECIMATION_EXPONENT = ALL_DECIMATIONS[-1]

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)


def calculate_psd(
    sig: np.ndarray, fs: float, algorithm: PSDAlgorithm
) -> tuple[np.ndarray, np.ndarray]:
    """
    Calculate the power spectral density.

    :param sig: The signal to calculate the PSD for.
    :param fs: The sampling frequency.
    :param algorithm: The PSD algorithm to use.
    :return: One-sided power spectral density.
    """

    # at beginning or end of signal, we sometimes have more glitches --> ignore
    # them (200 points less @ 16384 points doesn't hurt much)
    sig = sig[100:-100]

    num_pts = 256
    window = "hann"  # passed to scipy.signal.get_window for welch and lpsd

    sig = sig.astype(np.float64)

    if algorithm == PSDAlgorithm.WELCH:
        f, Pxx = signal.welch(
            sig, fs, window=window, nperseg=num_pts, scaling="density"
        )
    elif algorithm == PSDAlgorithm.LPSD:
        fmin = fs / len(sig) * 10  # lowest frequency of interest
        fmax = fs / 20.0  # highest frequency of interest

        f, Pxx = lpsd(
            sig,
            fs,
            window=window,
            fmin=fmin,
            fmax=fmax,
            Jdes=256,
            Kmin=2,
            scaling="density",
        )
    return f, Pxx


def residual_freq_noise(dt, sig, algorithm):
    fs = 1 / dt

    f, psd = calculate_psd(sig, fs, algorithm)
    # we want to have it in counts / Sqrt[Hz], not in (counts**2) / Hz
    psd = np.sqrt(psd)

    return f, psd


def psds_to_fitness(psds_by_decimation):
    fitness = 0

    for decimation, psd_data in psds_by_decimation.items():
        f, psd = psd_data
        fitness += sum(psd)

    return fitness


def generate_curve_uuid():
    return "".join(random.choice(string.ascii_lowercase) for i in range(10))


def decode_raw_error_frame(
    frame: object,
) -> tuple[np.ndarray, dict[str, object]]:
    """Validate a raw/PSD payload and restore exact Q10 decimal samples."""

    if not isinstance(frame, dict):
        raise TypeError("raw/PSD payload must be a semantic frame dictionary")
    metadata = frame.get("frame_metadata")
    if not isinstance(metadata, dict):
        raise ValueError("raw/PSD payload is missing frame_metadata")
    if metadata.get("frame_type") != "raw_psd":
        raise ValueError("raw/PSD payload has the wrong frame_type")
    if metadata.get("channel") != "error_signal_q10":
        raise ValueError("raw/PSD payload must contain the error_signal_q10 channel")
    if metadata.get("point_count") != RAW_PSD_POINTS:
        raise ValueError(
            f"raw/PSD metadata point_count must be {RAW_PSD_POINTS}"
        )
    if (
        metadata.get("error_fractional_bits")
        != ERROR_SIGNAL_Q10_FRACTIONAL_BITS
    ):
        raise ValueError(
            "raw/PSD payload has an incompatible error fixed-point format"
        )

    stored_q10 = np.asarray(frame.get("error_signal_q10"))
    if stored_q10.ndim != 1 or len(stored_q10) != RAW_PSD_POINTS:
        raise ValueError(
            f"raw/PSD error signal must contain {RAW_PSD_POINTS} samples"
        )
    if not np.issubdtype(stored_q10.dtype, np.integer):
        raise TypeError("raw/PSD error_signal_q10 samples must be integers")

    decimation = metadata.get("decimation")
    if isinstance(decimation, bool) or not isinstance(decimation, (int, np.integer)):
        raise ValueError("raw/PSD decimation must be a positive power of two")
    decimation = int(decimation)
    if decimation < 1 or decimation & (decimation - 1):
        raise ValueError("raw/PSD decimation must be a positive power of two")

    sample_interval_s = metadata.get("sample_interval_s")
    if isinstance(sample_interval_s, bool) or not isinstance(
        sample_interval_s, (int, float, np.integer, np.floating)
    ) or sample_interval_s <= 0:
        raise ValueError("raw/PSD sample_interval_s must be positive")
    expected_interval_s = decimation / SCOPE_CLOCK_HZ
    if not np.isclose(
        float(sample_interval_s), expected_interval_s, rtol=1e-12, atol=0.0
    ):
        raise ValueError("raw/PSD sample interval does not match decimation")

    decimal_error = stored_q10.astype(np.float64) / (
        1 << ERROR_SIGNAL_Q10_FRACTIONAL_BITS
    )
    return decimal_error, metadata


class PSDAcquisition:
    parameters: Parameters

    def __init__(self, control, parameters, is_child=False):
        self.decimation_index = 0

        self.recorded_signals_by_decimation = {}
        self.recorded_psds_by_decimation = {}

        self.running = True
        self.callbacks_added = False
        self.cleanup_started = False
        self.parameters = parameters
        self.control = control

        self.is_child = is_child

    def run(self):
        try:
            self.uuid = generate_curve_uuid()
            self.set_decimation(ALL_DECIMATIONS[0])
            self.add_callbacks()
            self.parameters.psd_acquisition_running.value = True
        except Exception as e:
            try:
                self.cleanup()
            except Exception:
                logger.exception("Failed to restore display mode after PSD start error")
            raise e

    def add_callbacks(self):
        self.parameters.acquisition_raw_data.add_callback(
            self.react_to_new_signal, call_immediately=False
        )
        self.callbacks_added = True

    def cleanup(self):
        if self.cleanup_started:
            return
        self.cleanup_started = True
        self.running = False
        self.parameters.psd_acquisition_running.value = False

        if self.callbacks_added:
            try:
                self.parameters.acquisition_raw_data.remove_callback(
                    self.react_to_new_signal
                )
            except Exception:
                logger.exception("Failed to detach PSD raw-frame callback")
            self.callbacks_added = False

        if not self.is_child:
            acquisition_paused = False
            try:
                self.control.exposed_pause_acquisition()
                acquisition_paused = True
                self.parameters.acquisition_raw_enabled.value = False
                self.parameters.acquisition_raw_filter_enabled.value = False
                self.control.exposed_write_registers()
            except Exception:
                logger.exception("Failed to switch PSD acquisition back to display mode")
            finally:
                if acquisition_paused:
                    try:
                        self.control.exposed_continue_acquisition()
                    except Exception:
                        logger.exception(
                            "Failed to resume acquisition after PSD cleanup"
                        )

        task_parameter = getattr(self.parameters, "task", None)
        if task_parameter is not None and task_parameter.value is self:
            task_parameter.value = None

    def react_to_new_signal(self, data_pickled):
        try:
            if not self.running or self.parameters.pause_acquisition.value:
                return

            frame = pickle.loads(data_pickled)
            error_signal, metadata = decode_raw_error_frame(frame)

            current_decimation = self.parameters.acquisition_raw_decimation.value
            expected_decimation = 1 << int(current_decimation)
            if int(metadata["decimation"]) != expected_decimation:
                logger.warning(
                    "Ignoring stale raw/PSD frame: expected decimation=%d, got %s",
                    expected_decimation,
                    metadata["decimation"],
                )
                return
            logger.debug(f"Recorded signal for decimation {current_decimation}")
            logger.debug(f"Recording took {time()-self.time_decimation_set} s")
            self.recorded_signals_by_decimation[current_decimation] = error_signal
            self.recorded_psds_by_decimation[current_decimation] = residual_freq_noise(
                float(metadata["sample_interval_s"]),
                error_signal,
                algorithm=self.parameters.psd_algorithm.value,
            )

            # this means that measurement time increases by a factor of 16 after
            # each measurement
            self.decimation_index += 4

            complete = (
                self.decimation_index
                > self.parameters.psd_acquisition_max_decimation.value
            )

            self.publish_psd_data(complete)

            if not complete:
                new_decimation = self.decimation_index
                logger.debug(f"Set new decimation {new_decimation}")
                self.set_decimation(new_decimation)
            else:
                self.cleanup()

        except Exception:
            logger.exception(
                "PSD frame processing failed; restoring normal display acquisition"
            )
            try:
                self.cleanup()
            except Exception:
                logger.exception("Failed to restore display mode after PSD frame error")

    def publish_psd_data(self, complete):
        data_pickled = pickle.dumps(
            {
                "uuid": self.uuid,
                "time": time(),
                "p": self.parameters.p.value,
                "i": self.parameters.i.value,
                "d": self.parameters.d.value,
                "signals": self.recorded_signals_by_decimation,
                "psds": self.recorded_psds_by_decimation,
                "fitness": psds_to_fitness(self.recorded_psds_by_decimation),
                "complete": complete,
            }
        )
        self.parameters.psd_data_partial.value = data_pickled
        if complete:
            # we have an extra parameter for complete psd data because partial psd data
            # may change quickly. This makes it possible that someone listening to
            # partial psd data may miss the complete data set because a new partial
            # trace is being recorded.
            self.parameters.psd_data_complete.value = data_pickled

    def set_decimation(self, decimation):
        if isinstance(decimation, bool) or not isinstance(
            decimation, (int, np.integer)
        ):
            raise TypeError("PSD decimation exponent must be an integer")
        decimation = int(decimation)
        if not 0 <= decimation <= MAX_SCOPE_DECIMATION_EXPONENT:
            raise ValueError(
                "PSD decimation exponent must be between 0 and "
                f"{MAX_SCOPE_DECIMATION_EXPONENT}"
            )
        self.time_decimation_set = time()
        self.control.exposed_pause_acquisition()
        self.parameters.acquisition_raw_decimation.value = decimation
        self.parameters.acquisition_raw_enabled.value = True

        # The deleted legacy raw-acquisition IIR is no longer a selectable
        # Scope source.  Keep its public parameters disabled for compatibility;
        # ScopeGen's per-frame averaging is the active decimation filter.
        self.parameters.acquisition_raw_filter_enabled.value = False
        self.parameters.acquisition_raw_filter_frequency.value = 0

        self.control.exposed_write_registers()
        # take care that new decimation was actually written to FPGA
        sleep(0.1)
        self.control.exposed_continue_acquisition()

    def exposed_stop(self):
        self.cleanup()
