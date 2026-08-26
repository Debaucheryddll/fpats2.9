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

import csv
import logging
import mmap
import os
import pickle
import subprocess
from datetime import datetime, timezone
from enum import Enum
from math import sqrt
from pathlib import Path
from random import random
from threading import Event, Lock, Thread
from time import monotonic, sleep
from typing import Any, Optional

import numpy as np
from linien_common.common import (
    CONTIGUOUS_CAPTURE_POINTS,
    DECIMATION,
    DISPLAY_FRAME_POINTS,
    ERROR_SIGNAL_Q10_FRACTIONAL_BITS,
    MHz,
    RAW_PSD_POINTS,
    SCOPE_BUFFER_POINTS,
    SCOPE_CLOCK_HZ,
)
from linien_common.config import ACQUISITION_PORT
from linien_server import csrmap
from linien_server.csr import PythonCSR
from linien_server.performance_stats import (
    PERFORMANCE_STATS_ENABLED,
    PerformanceStatsLogger,
)
from linien_server.tracking.fixed_point_utils import (
    CORDIC_MAGNITUDE_TO_INPUT_SCALE,
    FixedPointConverter,
)
from pyrp3.board import RedPitaya  # type: ignore
from pyrp3.instrument import TriggerSource  # type: ignore
from rpyc import Service
from rpyc.utils.server import ThreadedServer

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)

SIGNAL_FRAC_BITS = ERROR_SIGNAL_Q10_FRACTIONAL_BITS
SCOPE_STORAGE_BITS = 14
SCOPE_STORAGE_MASK = (1 << SCOPE_STORAGE_BITS) - 1
SCOPE_STORAGE_SIGN_BIT = 1 << (SCOPE_STORAGE_BITS - 1)
SCOPE_SIGNAL_BITS = 25
SCOPE_AMPLITUDE_SHIFT = SCOPE_SIGNAL_BITS - SCOPE_STORAGE_BITS
SCOPE_AMPLITUDE_BUFFER_OFFSET = 0x10000
SCOPE_ERROR_BUFFER_OFFSET = 0x20000
# pyrp3's /dev/mem-backed Scope reader is stable with the legacy 4096-word
# transfer size.  A single 16384-word request can cross a native mapping limit
# and terminate the ARM process with SIGBUS before Python can raise an exception.
SCOPE_READ_CHUNK_POINTS = 4096
SCOPE_TRIGGER_POLL_INTERVAL_S = 0.001
SCOPE_TRIGGER_MIN_TIMEOUT_S = 0.25
SCOPE_TRIGGER_TIMEOUT_MARGIN_S = 0.1
SCOPE_TRIGGER_TIMEOUT_FACTOR = 2.0
SCOPE_TRIGGER_MAX_ATTEMPTS = 3
SCOPE_FAILURE_BACKOFF_S = 0.05
SCOPE_MAX_DECIMATION_EXPONENT = 31
DEMOD_IIR_NOISE_GATE_THRESHOLD = 32
FAST_ADC_WIDTH = 14
FAST_IQ_WIDTH = csrmap.csr["fast_a_out_i"][2]
FAST_IQ_SHIFT = FAST_IQ_WIDTH - FAST_ADC_WIDTH
FAST_IQ_POWER_SHIFT = ((2 * FAST_IQ_WIDTH + 1) - FAST_IQ_WIDTH) + 1
FAST_IQ_RECORD_OUTPUT_DIR = Path("/data/testdata")
FAST_IQ_RECORD_SETTLE_TIME = 1.0
FAST_IQ_RECORD_TIME = 1.0
FAST_IQ_RECORD_INTERVAL = 0.01
AMPLITUDE_AB_RECORD_OUTPUT_DIR = Path("/data/testdata")
AMPLITUDE_AB_RECORD_RATE_HZ = 50.0
AMPLITUDE_AB_RECORD_INTERVAL_S = 1.0 / AMPLITUDE_AB_RECORD_RATE_HZ
AMPLITUDE_AB_RECORD_FIELDS = [
    "timestamp_utc",
    "elapsed_s",
    "amplitude_signal_a",
    "amplitude_signal_b",
]
CSR_MONITOR_RATE_HZ = 300.0
CSR_MONITOR_INTERVAL_S = 1.0 / CSR_MONITOR_RATE_HZ
CONTIGUOUS_CAPTURE_PHYS_ADDR = 0x01000000
CONTIGUOUS_CAPTURE_BYTES_PER_POINT = 8
CONTIGUOUS_CAPTURE_TIMEOUT_S = 2.0


class ScopeAcquisitionError(RuntimeError):
    """Raised after all attempts to acquire one Scope frame have failed."""


class ScopeAcquisitionTimeout(ScopeAcquisitionError):
    """Raised when a software-triggered Scope capture does not complete."""


class ScopeAcquisitionInterrupted(ScopeAcquisitionError):
    """Raised when capture is interrupted by pause or shutdown."""


class ScopeAcquisitionMode(str, Enum):
    """Mutually exclusive Scope payload modes."""

    DISPLAY = "display"
    RAW_PSD = "raw_psd"


def _csr_monitor_due(last_read: float, now: float) -> bool:
    return (now - last_read) + 1e-12 >= CSR_MONITOR_INTERVAL_S


def _scope_capture_duration_s(point_count: int, decimation: int) -> float:
    return (int(point_count) * int(decimation)) / SCOPE_CLOCK_HZ


def _scope_capture_timeout_s(point_count: int, decimation: int) -> float:
    expected_duration = _scope_capture_duration_s(point_count, decimation)
    return max(
        SCOPE_TRIGGER_MIN_TIMEOUT_S,
        expected_duration * SCOPE_TRIGGER_TIMEOUT_FACTOR
        + SCOPE_TRIGGER_TIMEOUT_MARGIN_S,
    )


def _to_signed(value: int, width: int) -> int:
    sign_bit = 1 << (width - 1)
    if value & sign_bit:
        return value - (1 << width)
    return value


def _cordic_raw_to_amplitude(raw_value: int, width: int) -> float:
    """Restore the pre-CORDIC I/Q amplitude expressed in Q15.10 units."""

    return FixedPointConverter.cordic_magnitude_to_amplitude(
        raw_value, width, SIGNAL_FRAC_BITS
    )


def _phase_to_degrees(value: int, width: int) -> float:
    return (value * 180.0) / (1 << (width - 1))


def _clamp_signed(value: int, limit: int) -> int:
    return max(-limit, min(value, limit))


def _has_csr(name: str) -> bool:
    return name in csrmap.csr


def _get_signed_csr(csr: PythonCSR, name: str) -> int | None:
    if not _has_csr(name):
        return None
    return _to_signed(int(csr.get(name)), csrmap.csr[name][2])


def _get_signed_from_raw(name: str, raw_values: dict[str, int]) -> int | None:
    if name not in raw_values or not _has_csr(name):
        return None
    return _to_signed(int(raw_values[name]), csrmap.csr[name][2])


def _decode_scope_lane(raw_values: np.ndarray, *, signed: bool) -> np.ndarray:
    """Decode one 14-bit lane without applying the other lane's signedness."""

    values = (raw_values & SCOPE_STORAGE_MASK).astype(np.int32)
    if signed:
        values[values >= SCOPE_STORAGE_SIGN_BIT] -= 1 << SCOPE_STORAGE_BITS
        return values.astype(np.int16)
    return values.astype(np.uint16)


def _unpack_scope_pair(
    raw_words: Any, *, low_signed: bool, high_signed: bool
) -> tuple[np.ndarray, np.ndarray]:
    """Unpack the fixed ``{2'b0, high, 2'b0, low}`` Scope word layout."""

    words = np.asarray(raw_words, dtype=np.uint32).reshape(-1)
    low = _decode_scope_lane(words, signed=low_signed)
    high = _decode_scope_lane(words >> 16, signed=high_signed)
    return low, high


def _scope_amplitude_to_input_scale(scope_values: np.ndarray) -> np.ndarray:
    """Restore an unsigned Scope amplitude to the server's input-I/Q scale."""

    raw_25bit = np.asarray(scope_values, dtype=np.float64) * (
        1 << SCOPE_AMPLITUDE_SHIFT
    )
    return (
        raw_25bit
        / (1 << SIGNAL_FRAC_BITS)
        * CORDIC_MAGNITUDE_TO_INPUT_SCALE
    )


def _build_scope_display_frame(
    channels: dict[str, np.ndarray],
    *,
    decimation: int,
    sequence: int,
    trigger_source: str,
    timestamp_utc: str | None = None,
) -> dict[str, Any]:
    """Build the semantic 16384-point display-frame payload.

    Error samples remain exact signed Q10 integers here.  The GUI will divide
    them by 1024 in Stage 6, so the fractional information is never rounded or
    discarded during transport.
    """

    required_channels = (
        "amplitude_a",
        "amplitude_b",
        "error_signal_q10",
        "auxiliary_signal",
    )
    missing = [name for name in required_channels if name not in channels]
    if missing:
        raise KeyError(f"missing Scope channels: {', '.join(missing)}")

    channel_arrays = {
        name: np.asarray(channels[name]) for name in required_channels
    }
    if any(values.ndim != 1 for values in channel_arrays.values()):
        raise ValueError("Scope display channels must be one-dimensional")
    lengths = {len(values) for values in channel_arrays.values()}
    if lengths != {DISPLAY_FRAME_POINTS}:
        raise ValueError(
            "display frame must contain exactly "
            f"{DISPLAY_FRAME_POINTS} samples in every channel"
        )
    if isinstance(decimation, bool) or not isinstance(
        decimation, (int, np.integer)
    ) or decimation < 1:
        raise ValueError("decimation must be a positive integer")
    decimation = int(decimation)

    error_signal_q10 = np.asarray(
        channel_arrays["error_signal_q10"], dtype=np.int16
    )
    auxiliary_signal = np.asarray(
        channel_arrays["auxiliary_signal"], dtype=np.int16
    )
    if timestamp_utc is None:
        timestamp_utc = datetime.now(timezone.utc).isoformat()

    return {
        "amplitude_signal_a": _scope_amplitude_to_input_scale(
            channel_arrays["amplitude_a"]
        ),
        "amplitude_signal_b": _scope_amplitude_to_input_scale(
            channel_arrays["amplitude_b"]
        ),
        "error_signal": error_signal_q10,
        "auxiliary_signal": auxiliary_signal,
        "frame_metadata": {
            "frame_type": ScopeAcquisitionMode.DISPLAY.value,
            "sequence": int(sequence),
            "point_count": DISPLAY_FRAME_POINTS,
            "decimation": decimation,
            "sample_interval_s": decimation / SCOPE_CLOCK_HZ,
            "trigger_source": str(trigger_source),
            "timestamp_utc": timestamp_utc,
            "error_fractional_bits": SIGNAL_FRAC_BITS,
            "amplitude_storage_shift": SCOPE_AMPLITUDE_SHIFT,
        },
    }


def _build_scope_raw_error_frame(
    error_signal_q10: np.ndarray,
    *,
    decimation: int,
    sequence: int,
    trigger_source: str,
    timestamp_utc: str | None = None,
) -> dict[str, Any]:
    """Build one semantic 16384-point raw/PSD error frame.

    Samples remain exact signed Q10 storage integers.  Consumers recover the
    represented decimal value by dividing by ``2**error_fractional_bits``.
    """

    values = np.asarray(error_signal_q10)
    if values.ndim != 1 or len(values) != RAW_PSD_POINTS:
        raise ValueError(
            "raw/PSD frame must contain exactly "
            f"{RAW_PSD_POINTS} one-dimensional error samples"
        )
    if isinstance(decimation, bool) or not isinstance(
        decimation, (int, np.integer)
    ):
        raise ValueError("decimation must be a positive power of two")
    decimation = int(decimation)
    if decimation < 1 or decimation & (decimation - 1):
        raise ValueError("decimation must be a positive power of two")
    if timestamp_utc is None:
        timestamp_utc = datetime.now(timezone.utc).isoformat()

    return {
        "error_signal_q10": values.astype(np.int16, copy=False),
        "frame_metadata": {
            "frame_type": ScopeAcquisitionMode.RAW_PSD.value,
            "channel": "error_signal_q10",
            "sequence": int(sequence),
            "point_count": RAW_PSD_POINTS,
            "decimation": decimation,
            "sample_interval_s": decimation / SCOPE_CLOCK_HZ,
            "trigger_source": str(trigger_source),
            "timestamp_utc": timestamp_utc,
            "error_fractional_bits": SIGNAL_FRAC_BITS,
        },
    }


def _build_contiguous_scope_frame(
    packed_words: np.ndarray,
    *,
    decimation: int,
    timestamp_utc: str | None = None,
) -> dict[str, Any]:
    """Decode one hardware-guaranteed contiguous DDR capture."""

    words = np.asarray(packed_words, dtype=np.uint64).reshape(-1)
    if len(words) != CONTIGUOUS_CAPTURE_POINTS:
        raise ValueError(
            "contiguous capture must contain exactly "
            f"{CONTIGUOUS_CAPTURE_POINTS} packed samples"
        )
    if timestamp_utc is None:
        timestamp_utc = datetime.now(timezone.utc).isoformat()

    amplitude_a = _decode_scope_lane(words, signed=False)
    amplitude_b = _decode_scope_lane(words >> 16, signed=False)
    error_signal_q10 = _decode_scope_lane(words >> 32, signed=True)
    auxiliary_signal = _decode_scope_lane(words >> 48, signed=True)
    return {
        "amplitude_signal_a": _scope_amplitude_to_input_scale(amplitude_a),
        "amplitude_signal_b": _scope_amplitude_to_input_scale(amplitude_b),
        "error_signal": error_signal_q10,
        "auxiliary_signal": auxiliary_signal,
        "frame_metadata": {
            "frame_type": "contiguous_capture",
            "sequence": None,
            "point_count": CONTIGUOUS_CAPTURE_POINTS,
            "decimation": int(decimation),
            "sample_interval_s": int(decimation) / SCOPE_CLOCK_HZ,
            "capture_duration_s": (
                CONTIGUOUS_CAPTURE_POINTS * int(decimation) / SCOPE_CLOCK_HZ
            ),
            "trigger_source": "software_start_ddr",
            "timestamp_utc": timestamp_utc,
            "error_fractional_bits": SIGNAL_FRAC_BITS,
            "amplitude_storage_shift": SCOPE_AMPLITUDE_SHIFT,
            "continuity_verified": True,
            "storage": "reserved_ddr_hp0",
        },
    }


class AcquisitionService(Service):
    def __init__(self) -> None:
        super(AcquisitionService, self).__init__()
        stop_nginx()       # 停止redpitaya板子上自带的程序
        flash_fpga()       # 将本控制程序烧入FPGA中进行控制

        self.red_pitaya = RedPitaya() # 实例化一个板子对象，是pyrp3库所提供的功能
        self.csr = PythonCSR(self.red_pitaya)
        self.csr_access_lock = Lock()
        self.scope_operation_lock = Lock()
        self.csr_queue: list[tuple[str, int]] = []
        self.csr_iir_queue: list[tuple[str, list[float], list[float]]] = []

        self.data: bytes | None = pickle.dumps(None)
        self.data_was_raw = False
        self.data_hash: float | None = None
        self.data_uuid: float | None = None
        self.latest_state: dict[str, int | float | None] | None = None
        self.latest_state_version = 0
        self.latest_state_uuid: float | None = None
        self.latest_state_lock = Lock()
        self.scope_acquisition_status_lock = Lock()
        self.scope_acquisition_status: dict[str, Any] = {
            "state": "starting",
            "healthy": True,
            "mode": ScopeAcquisitionMode.DISPLAY.value,
            "consecutive_failures": 0,
            "last_error": None,
        }
        self.scope_frame_sequence = 0
        self.power_ab_record_start_monotonic: float | None = None
        self.power_ab_record_path: Path | None = None
        self.power_ab_record_stop_event = Event()
        self.power_ab_record_thread: Thread | None = None
        # Power samples are not cached by default. GUI power display uses the
        # real-time ``data`` dictionary returned by read_data().
        # self.power_samples: list[tuple[str, float, float, float]] = []
        self.performance_stats = PerformanceStatsLogger(
            "acquisition", enabled=PERFORMANCE_STATS_ENABLED
        )
        self.fast_a_iq_record_generation = 0
        self.fast_a_iq_record_lock = Lock()

        self.locked = False
        self.exposed_set_sweep_speed(9)

        self.fetch_additional_signals = True
        self.scope_mode_lock = Lock()
        self.scope_acquisition_mode = ScopeAcquisitionMode.DISPLAY
        self.scope_mode_generation = 0
        self.raw_acquisition_decimation = 0

        self.dual_channel = False

        self.stop_event = Event()
        self.pause_event = Event()
        self.skip_next_data_event = Event()
        self.slow_data_cache: dict[str, int | float | None] = {}
        self.slow_data_dirty = True
        self._scalar_monitor_enabled = True
        self._last_csr_monitor_read = 0.0

        self.thread = Thread(
            target=self._acquisition_loop,
            args=(
                self.stop_event,
                self.pause_event,
                self.skip_next_data_event,
            ),
            daemon=True,
        )
        self.thread.start()

    def _acquisition_loop(
        self, stop_event: Event, pause_event: Event, skip_next_data_event: Event
    ) -> None:
        while not stop_event.is_set():
            self.performance_stats.count("loop_iterations")
            had_csr_updates = False
            while self.csr_queue:
                key, value = self.csr_queue.pop(0)
                self._csr_set(key, value)
                self.performance_stats.count("csr_set_calls")
                had_csr_updates = True

            while self.csr_iir_queue:
                name, b, a = self.csr_iir_queue.pop(0)
                self._csr_set_iir(name, b, a)
                self.performance_stats.count("csr_iir_set_calls")
                had_csr_updates = True

            if had_csr_updates:
                self.slow_data_dirty = True


            if pause_event.is_set():
                stop_event.wait(SCOPE_TRIGGER_POLL_INTERVAL_S)
                continue

            try:
                with self.scope_operation_lock:
                    if pause_event.is_set():
                        raise ScopeAcquisitionInterrupted(
                            "Scope acquisition paused before capture"
                        )
                    payload, is_raw = self._acquire_scope_payload(
                        stop_event, pause_event
                    )
            except ScopeAcquisitionInterrupted:
                continue
            except ScopeAcquisitionError:
                logger.exception(
                    "Scope acquisition failed after %d attempts; thread remains active",
                    SCOPE_TRIGGER_MAX_ATTEMPTS,
                )
                stop_event.wait(SCOPE_FAILURE_BACKOFF_S)
                continue
            except Exception as exc:
                logger.exception(
                    "Unexpected Scope acquisition error; thread remains active"
                )
                self._set_scope_acquisition_status(
                    state="error",
                    healthy=False,
                    last_error=repr(exc),
                )
                stop_event.wait(SCOPE_FAILURE_BACKOFF_S)
                continue

            if pause_event.is_set():
                continue

            self._refresh_scalar_state_if_due()

            if skip_next_data_event.is_set():
                skip_next_data_event.clear()
            else:
                pickle_start = monotonic()
                self.data = pickle.dumps(payload)
                self.performance_stats.duration(
                    "pickle_dumps", monotonic() - pickle_start
                )
                self.data_was_raw = is_raw
                self.data_hash = random()
                self.performance_stats.count("published_data_updates")
                self.performance_stats.flush_if_due()

    def _set_scope_acquisition_status(self, **updates: Any) -> None:
        with self.scope_acquisition_status_lock:
            self.scope_acquisition_status.update(updates)

    def _scope_mode_snapshot(
        self,
    ) -> tuple[ScopeAcquisitionMode, int, int]:
        with self.scope_mode_lock:
            return (
                self.scope_acquisition_mode,
                self.raw_acquisition_decimation,
                self.scope_mode_generation,
            )

    def _acquire_scope_payload(
        self, stop_event: Event, pause_event: Event
    ) -> tuple[Any, bool]:
        mode, raw_decimation_exponent, generation = self._scope_mode_snapshot()
        if mode is ScopeAcquisitionMode.RAW_PSD:
            decimation = 1 << raw_decimation_exponent
            payload = self._acquire_scope_frame(
                point_count=RAW_PSD_POINTS,
                decimation=decimation,
                raw=True,
                stop_event=stop_event,
                pause_event=pause_event,
            )
            is_raw = True
        else:
            payload = self._acquire_scope_frame(
                point_count=DISPLAY_FRAME_POINTS,
                decimation=DECIMATION,
                raw=False,
                stop_event=stop_event,
                pause_event=pause_event,
            )
            is_raw = False

        with self.scope_mode_lock:
            if generation != self.scope_mode_generation:
                raise ScopeAcquisitionInterrupted(
                    "Scope acquisition mode changed before frame publication"
                )
        return payload, is_raw

    def _refresh_scalar_state_if_due(self, now: float | None = None) -> bool:
        """Refresh low-speed CSR state without coupling it to frame publication."""

        if not getattr(self, "_scalar_monitor_enabled", False):
            return False
        if now is None:
            now = monotonic()
        if not _csr_monitor_due(self._last_csr_monitor_read, now):
            return False

        self._last_csr_monitor_read = now
        read_start = monotonic()
        try:
            scalar_state = self.read_data()
        except Exception:
            logger.exception("Low-speed CSR state read failed; Scope frames continue")
            return False

        self._update_latest_state(scalar_state)
        self.performance_stats.duration("read_data", monotonic() - read_start)
        return True

    def _csr_get(self, key: str) -> int:
        with self.csr_access_lock:
            return int(self.csr.get(key))

    def _csr_get_many(self, keys: list[str]) -> dict[str, int]:
        with self.csr_access_lock:
            return self.csr.get_many(keys)

    def _csr_set(self, key: str, value: int) -> None:
        with self.csr_access_lock:
            self.csr.set(key, value)

    def _csr_set_iir(self, name: str, b: list[float], a: list[float]) -> None:
        with self.csr_access_lock:
            self.csr.set_iir(name, b, a)

    def _update_latest_state(self, state: dict[str, int | float | None]) -> None:
        with self.latest_state_lock:
            self.latest_state = state
            self.latest_state_version += 1
            self.latest_state_uuid = self.data_uuid

    def _clear_latest_state(self) -> None:
        with self.latest_state_lock:
            self.latest_state = None
            self.latest_state_uuid = None

    def _make_amplitude_ab_record_path(self) -> Path:
        filename = (
            f"amplitude_ab_samples_{datetime.utcnow():%Y%m%d_%H%M%S_%f}.csv"
        )
        return AMPLITUDE_AB_RECORD_OUTPUT_DIR / filename

    def _power_ab_recording_running(self) -> bool:
        thread = self.power_ab_record_thread
        if thread is None or self.power_ab_record_stop_event.is_set():
            return False
        is_alive = getattr(thread, "is_alive", None)
        return True if is_alive is None else bool(is_alive())

    def exposed_get_amplitude_ab_recording_status(
        self,
    ) -> dict[str, str | bool | float | None]:
        return {
            "running": self._power_ab_recording_running(),
            "path": str(self.power_ab_record_path)
            if self.power_ab_record_path is not None
            else None,
            "rate_hz": AMPLITUDE_AB_RECORD_RATE_HZ,
        }

    def exposed_start_amplitude_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        if self._power_ab_recording_running():
            return self.exposed_get_amplitude_ab_recording_status()

        self.power_ab_record_start_monotonic = None
        self.power_ab_record_path = self._make_amplitude_ab_record_path()
        self.power_ab_record_stop_event = Event()
        self.power_ab_record_thread = Thread(
            target=self._amplitude_ab_record_loop,
            args=(
                self.power_ab_record_stop_event,
                self.power_ab_record_path,
            ),
            daemon=True,
        )
        self.power_ab_record_thread.start()
        return self.exposed_get_amplitude_ab_recording_status()

    def exposed_stop_amplitude_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        thread = self.power_ab_record_thread
        if thread is not None:
            self.power_ab_record_stop_event.set()
            thread.join()
            self.power_ab_record_thread = None
        return self.exposed_get_amplitude_ab_recording_status()

    # Backward-compatible RPC aliases. The GUI and standalone recorder script will
    # migrate to the amplitude names in their respective follow-up changes.
    def exposed_get_power_ab_recording_status(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_get_amplitude_ab_recording_status()

    def exposed_start_power_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_start_amplitude_ab_recording()

    def exposed_stop_power_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_stop_amplitude_ab_recording()

    def _snapshot_latest_amplitude_ab(self) -> tuple[float, float] | None:
        with self.latest_state_lock:
            if self.latest_state is None:
                return None
            amplitude_signal_a = self.latest_state.get("amplitude_signal_a")
            amplitude_signal_b = self.latest_state.get("amplitude_signal_b")
        if amplitude_signal_a is None or amplitude_signal_b is None:
            return None
        try:
            return float(amplitude_signal_a), float(amplitude_signal_b)
        except (TypeError, ValueError):
            return None

    def _write_amplitude_ab_record_sample(
        self,
        writer: csv.DictWriter,
        sample_monotonic: float,
        timestamp_utc: str | None = None,
    ) -> bool:
        snapshot = self._snapshot_latest_amplitude_ab()
        if snapshot is None:
            return False
        amplitude_signal_a, amplitude_signal_b = snapshot
        if self.power_ab_record_start_monotonic is None:
            self.power_ab_record_start_monotonic = sample_monotonic
        elapsed_s = max(0.0, sample_monotonic - self.power_ab_record_start_monotonic)
        writer.writerow(
            {
                "timestamp_utc": timestamp_utc
                or datetime.utcnow().isoformat(timespec="microseconds"),
                "elapsed_s": f"{elapsed_s:.9f}",
                "amplitude_signal_a": f"{amplitude_signal_a:.9f}",
                "amplitude_signal_b": f"{amplitude_signal_b:.9f}",
            }
        )
        return True

    def _amplitude_ab_record_loop(
        self,
        stop_event: Event,
        output_path: Path,
    ) -> None:
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with output_path.open("w", newline="") as csv_file:
                writer = csv.DictWriter(
                    csv_file, fieldnames=AMPLITUDE_AB_RECORD_FIELDS
                )
                writer.writeheader()
                next_sample_monotonic = monotonic()
                while not stop_event.is_set():
                    if self._write_amplitude_ab_record_sample(writer, monotonic()):
                        csv_file.flush()
                    # Schedule against an absolute deadline so CSV formatting and
                    # flush time do not accumulate into the nominal 20 ms period.
                    next_sample_monotonic += AMPLITUDE_AB_RECORD_INTERVAL_S
                    now = monotonic()
                    if next_sample_monotonic <= now:
                        missed_intervals = (
                            int(
                                (now - next_sample_monotonic)
                                / AMPLITUDE_AB_RECORD_INTERVAL_S
                            )
                            + 1
                        )
                        next_sample_monotonic += (
                            missed_intervals * AMPLITUDE_AB_RECORD_INTERVAL_S
                        )
                    stop_event.wait(max(0.0, next_sample_monotonic - now))
                if self._write_amplitude_ab_record_sample(writer, monotonic()):
                    csv_file.flush()
        except OSError:
            logger.exception(
                "Failed to record amplitude A/B samples to %s", output_path
            )

    def _read_slow_data(self) -> dict[str, int | float | None]:
        slow_keys = ["logic_pid_setpoint"]
        slow_raw = self._csr_get_many(slow_keys)

        pid_setpoint = _get_signed_from_raw("logic_pid_setpoint", slow_raw)
        return {"pid_setpoint": pid_setpoint}

    def read_data(self) -> dict[str, int | float | None]:
        fast_keys = [
            "err_calc_out_e",
            "err_calc_amplitude_signal_out",
            "err_calc_amplitude_signal_a_out",
            "err_calc_amplitude_signal_b_out",
            "scan_tracker_fsm_state",
            "scan_tracker_power_level",
            "kalman_targets_power_threshold_target_cmd",
        ]
        raw_values = self._csr_get_many(fast_keys)

        error_signal = _get_signed_from_raw("err_calc_out_e", raw_values)
        if error_signal is None:
            raise KeyError("err_calc_out_e")
        error_signal = _clamp_signed(error_signal, 1 << SIGNAL_FRAC_BITS)
        amplitude_signal_raw = int(raw_values["err_calc_amplitude_signal_out"])
        amplitude_signal = _cordic_raw_to_amplitude(
            amplitude_signal_raw,
            csrmap.csr["err_calc_amplitude_signal_out"][2],
        )
        amplitude_a_raw = int(raw_values["err_calc_amplitude_signal_a_out"])
        amplitude_b_raw = int(raw_values["err_calc_amplitude_signal_b_out"])
        amplitude_signal_a = _cordic_raw_to_amplitude(
            amplitude_a_raw,
            csrmap.csr["err_calc_amplitude_signal_a_out"][2],
        )
        amplitude_signal_b = _cordic_raw_to_amplitude(
            amplitude_b_raw,
            csrmap.csr["err_calc_amplitude_signal_b_out"][2],
        )
        scan_tracker_state = int(raw_values["scan_tracker_fsm_state"])
        scan_tracker_power_level = _cordic_raw_to_amplitude(
            int(raw_values["scan_tracker_power_level"]),
            csrmap.csr["scan_tracker_power_level"][2],
        )
        amplitude_sum_threshold = _cordic_raw_to_amplitude(
            int(raw_values["kalman_targets_power_threshold_target_cmd"]),
            csrmap.csr["kalman_targets_power_threshold_target_cmd"][2],
        )
        if self.slow_data_dirty or not self.slow_data_cache:
            self.slow_data_cache = self._read_slow_data()
            self.slow_data_dirty = False
        data = {
            "error_signal": error_signal,
            "amplitude_signal": amplitude_signal,
            "amplitude_signal_a": amplitude_signal_a,
            "amplitude_signal_b": amplitude_signal_b,
            "amplitude_sum_threshold": amplitude_sum_threshold,
            "scan_tracker_state": scan_tracker_state,
            "scan_tracker_power_level": scan_tracker_power_level,
        }
        data.update(self.slow_data_cache)
        # Runtime signal-history caching is disabled to avoid unnecessary memory
        # growth and per-sample append overhead.
        return data

    def _read_scope_words(
        self, offset: int, addr: int, data_length: int
    ) -> np.ndarray:
        """Read Scope words in bounded transfers with circular ordering.

        A complete physical frame is always fetched as four fixed 4096-word
        reads and only then rotated to ``addr``.  Keeping every pyrp3 transfer
        inside the proven legacy size avoids native SIGBUS failures while the
        returned semantic frame remains 16384 points long.
        """

        if isinstance(data_length, bool) or not isinstance(
            data_length, (int, np.integer)
        ):
            raise TypeError("Scope read length must be an integer")
        data_length = int(data_length)
        if not 0 <= data_length <= SCOPE_BUFFER_POINTS:
            raise ValueError(
                f"Scope read length must be between 0 and {SCOPE_BUFFER_POINTS}"
            )
        if data_length == 0:
            return np.empty(0, dtype=np.uint32)

        start = int(addr) % SCOPE_BUFFER_POINTS

        def read_chunk(chunk_start: int, chunk_length: int) -> np.ndarray:
            raw_chunk = self.red_pitaya.scope.reads(
                offset + (4 * chunk_start), chunk_length
            )
            chunk = np.asarray(raw_chunk, dtype=np.uint32).reshape(-1).copy()
            if chunk.size != chunk_length:
                raise IOError(
                    "Scope returned "
                    f"{chunk.size} words for a {chunk_length}-word read"
                )
            return chunk

        if data_length == SCOPE_BUFFER_POINTS:
            physical_chunks = [
                read_chunk(chunk_start, SCOPE_READ_CHUNK_POINTS)
                for chunk_start in range(
                    0, SCOPE_BUFFER_POINTS, SCOPE_READ_CHUNK_POINTS
                )
            ]
            physical_frame = np.concatenate(physical_chunks)
            if start == 0:
                return physical_frame
            return np.concatenate(
                (physical_frame[start:], physical_frame[:start])
            )

        chunks = []
        consumed = 0
        while consumed < data_length:
            chunk_start = (start + consumed) % SCOPE_BUFFER_POINTS
            chunk_length = min(
                SCOPE_READ_CHUNK_POINTS,
                data_length - consumed,
                SCOPE_BUFFER_POINTS - chunk_start,
            )
            chunks.append(read_chunk(chunk_start, chunk_length))
            consumed += chunk_length

        return chunks[0] if len(chunks) == 1 else np.concatenate(chunks)

    def read_scope_frame_channels(
        self, addr: int, data_length: int = DISPLAY_FRAME_POINTS
    ) -> dict[str, np.ndarray]:
        """Read and decode all four semantic ScopeGen channels."""

        amplitude_words = self._read_scope_words(
            SCOPE_AMPLITUDE_BUFFER_OFFSET, addr, data_length
        )
        error_words = self._read_scope_words(
            SCOPE_ERROR_BUFFER_OFFSET, addr, data_length
        )
        amplitude_a, amplitude_b = _unpack_scope_pair(
            amplitude_words, low_signed=False, high_signed=False
        )
        error_signal_q10, auxiliary_signal = _unpack_scope_pair(
            error_words, low_signed=True, high_signed=True
        )
        return {
            "amplitude_a": amplitude_a,
            "amplitude_b": amplitude_b,
            "error_signal_q10": error_signal_q10,
            "auxiliary_signal": auxiliary_signal,
        }

    def read_scope_display_frame(
        self,
        addr: int,
        *,
        decimation: int,
        sequence: int,
        trigger_source: str,
        timestamp_utc: str | None = None,
    ) -> dict[str, Any]:
        """Read one 16384-point frame and attach display metadata."""

        channels = self.read_scope_frame_channels(
            addr, data_length=DISPLAY_FRAME_POINTS
        )
        return _build_scope_display_frame(
            channels,
            decimation=decimation,
            sequence=sequence,
            trigger_source=trigger_source,
            timestamp_utc=timestamp_utc,
        )

    def read_scope_raw_error_frame(
        self,
        addr: int,
        *,
        decimation: int,
        sequence: int,
        trigger_source: str,
        timestamp_utc: str | None = None,
    ) -> dict[str, Any]:
        """Read the semantic Q10 error lane for one complete raw/PSD frame."""

        error_words = self._read_scope_words(
            SCOPE_ERROR_BUFFER_OFFSET, addr, RAW_PSD_POINTS
        )
        error_signal_q10, _auxiliary_signal = _unpack_scope_pair(
            error_words, low_signed=True, high_signed=True
        )
        return _build_scope_raw_error_frame(
            error_signal_q10,
            decimation=decimation,
            sequence=sequence,
            trigger_source=trigger_source,
            timestamp_utc=timestamp_utc,
        )

    def _reset_scope_writer(self) -> None:
        """Return the Scope writer and trigger selector to an idle state."""

        scope = self.red_pitaya.scope
        scope.reset_writestate_machine(v=True)
        scope.arm_trigger(v=False)
        scope.trigger_source = TriggerSource.none
        scope.reset_writestate_machine(v=False)

    def program_acquisition_and_rearm(
        self,
        point_count: int = DISPLAY_FRAME_POINTS,
        decimation: int = DECIMATION,
    ) -> None:
        """Configure, arm, and issue one immediate software trigger.

        ``pyrp3.Scope.rearm`` is intentionally not used because pyrp3 2.1.0
        overwrites ``trigger_delay`` with the physical 16384-point depth.
        """

        point_count = int(point_count)
        decimation = int(decimation)
        if not 1 <= point_count <= SCOPE_BUFFER_POINTS:
            raise ValueError(
                f"point_count must be between 1 and {SCOPE_BUFFER_POINTS}"
            )
        if decimation < 1 or decimation & (decimation - 1):
            raise ValueError("decimation must be a positive power of two")

        scope = self.red_pitaya.scope
        self._reset_scope_writer()
        scope.data_decimation = decimation
        scope.trigger_delay = point_count - 1
        scope.average = True
        scope.arm_trigger(v=True)
        scope.trigger_source = TriggerSource.immediately

    def _wait_for_scope_completion(
        self,
        *,
        point_count: int,
        decimation: int,
        timeout_s: float,
        stop_event: Event,
        pause_event: Event,
    ) -> None:
        started = monotonic()
        deadline = started + float(timeout_s)
        earliest_completion = started + _scope_capture_duration_s(
            point_count, decimation
        )
        last_trigger_source: int | None = None

        while True:
            if stop_event.is_set() or pause_event.is_set():
                raise ScopeAcquisitionInterrupted(
                    "Scope acquisition interrupted by pause or shutdown"
                )

            last_trigger_source = int(self.red_pitaya.scope.trigger_source)
            now = monotonic()
            self._refresh_scalar_state_if_due(now)
            if (
                last_trigger_source == int(TriggerSource.none)
                and now >= earliest_completion
            ):
                return
            if now >= deadline:
                raise ScopeAcquisitionTimeout(
                    "Scope software trigger timed out: "
                    f"points={point_count}, decimation={decimation}, "
                    f"timeout_s={timeout_s:.6f}, "
                    f"trigger_source={last_trigger_source}"
                )

            sleep(min(SCOPE_TRIGGER_POLL_INTERVAL_S, max(0.0, deadline - now)))

    def _acquire_scope_frame(
        self,
        *,
        point_count: int,
        decimation: int,
        raw: bool,
        stop_event: Event,
        pause_event: Event,
        timeout_s: float | None = None,
    ) -> Any:
        if timeout_s is None:
            timeout_s = _scope_capture_timeout_s(point_count, decimation)

        last_timeout: ScopeAcquisitionTimeout | None = None
        for attempt in range(1, SCOPE_TRIGGER_MAX_ATTEMPTS + 1):
            try:
                self._set_scope_acquisition_status(
                    state="capturing",
                    healthy=True,
                    mode=(
                        ScopeAcquisitionMode.RAW_PSD.value
                        if raw
                        else ScopeAcquisitionMode.DISPLAY.value
                    ),
                    attempt=attempt,
                    point_count=point_count,
                    decimation=decimation,
                    trigger_source="software_immediate",
                    last_error=None,
                )
                self.program_acquisition_and_rearm(point_count, decimation)
                self._wait_for_scope_completion(
                    point_count=point_count,
                    decimation=decimation,
                    timeout_s=timeout_s,
                    stop_event=stop_event,
                    pause_event=pause_event,
                )
                if stop_event.is_set() or pause_event.is_set():
                    raise ScopeAcquisitionInterrupted(
                        "Scope acquisition interrupted before frame read"
                    )

                write_pointer = int(
                    self.red_pitaya.scope.write_pointer_trigger
                )
                if raw:
                    payload = self.read_scope_raw_error_frame(
                        write_pointer,
                        decimation=decimation,
                        sequence=self.scope_frame_sequence,
                        trigger_source="software_immediate",
                    )
                else:
                    payload = self.read_scope_display_frame(
                        write_pointer,
                        decimation=decimation,
                        sequence=self.scope_frame_sequence,
                        trigger_source="software_immediate",
                    )
                self.scope_frame_sequence += 1

                self._set_scope_acquisition_status(
                    state="ready",
                    healthy=True,
                    attempt=attempt,
                    consecutive_failures=0,
                    last_error=None,
                    last_write_pointer=write_pointer,
                )
                return payload
            except ScopeAcquisitionInterrupted:
                self._reset_scope_writer()
                self._set_scope_acquisition_status(
                    state="paused" if pause_event.is_set() else "stopped",
                    healthy=True,
                )
                raise
            except ScopeAcquisitionTimeout as exc:
                last_timeout = exc
                logger.warning(
                    "Scope software-trigger attempt %d/%d timed out: %s",
                    attempt,
                    SCOPE_TRIGGER_MAX_ATTEMPTS,
                    exc,
                )
                self._set_scope_acquisition_status(
                    state=(
                        "retrying"
                        if attempt < SCOPE_TRIGGER_MAX_ATTEMPTS
                        else "error"
                    ),
                    healthy=False,
                    attempt=attempt,
                    consecutive_failures=attempt,
                    last_error=str(exc),
                )
                self._reset_scope_writer()

        raise ScopeAcquisitionError(
            "Scope software trigger failed after "
            f"{SCOPE_TRIGGER_MAX_ATTEMPTS} attempts"
        ) from last_timeout

    def _fast_a_iq_record_is_current(self, generation: int) -> bool:
        with self.fast_a_iq_record_lock:
            return generation == self.fast_a_iq_record_generation

    def exposed_record_fast_a_iq_average(
        self,
        modulation_frequency_word: int,
        settle_time: float = FAST_IQ_RECORD_SETTLE_TIME,
        record_time: float = FAST_IQ_RECORD_TIME,
        sample_interval: float = FAST_IQ_RECORD_INTERVAL,
        output_dir: str = str(FAST_IQ_RECORD_OUTPUT_DIR),
    ) -> None:
        with self.fast_a_iq_record_lock:
            self.fast_a_iq_record_generation += 1
            generation = self.fast_a_iq_record_generation

        thread = Thread(
            target=self._record_fast_a_iq_average,
            args=(
                generation,
                int(modulation_frequency_word),
                float(settle_time),
                float(record_time),
                float(sample_interval),
                output_dir,
            ),
            daemon=True,
        )
        thread.start()

    def _record_fast_a_iq_average(
        self,
        generation: int,
        modulation_frequency_word: int,
        settle_time: float,
        record_time: float,
        sample_interval: float,
        output_dir: str,
    ) -> None:
        try:
            settle_time = max(0.0, settle_time)
            record_time = max(0.0, record_time)
            sample_interval = max(0.001, sample_interval)
            modulation_frequency_mhz = modulation_frequency_word / MHz

            logger.info(
                "Scheduling fast_a_out_i/q record for %.6f MHz: settle %.3fs, "
                "record %.3fs",
                modulation_frequency_mhz,
                settle_time,
                record_time,
            )

            sleep(settle_time)
            if not self._fast_a_iq_record_is_current(generation):
                return

            samples: list[dict[str, float | int | str]] = []
            start_time = monotonic()
            deadline = start_time + record_time
            sample_idx = 0

            while monotonic() < deadline:
                if not self._fast_a_iq_record_is_current(generation):
                    return

                sample_keys = ["fast_a_out_i", "fast_a_out_q"]
                if _has_csr("err_calc_amplitude_signal_a_out"):
                    sample_keys.append("err_calc_amplitude_signal_a_out")
                raw_values = self._csr_get_many(sample_keys)

                i_value = _get_signed_from_raw("fast_a_out_i", raw_values)
                q_value = _get_signed_from_raw("fast_a_out_q", raw_values)
                if i_value is None or q_value is None:
                    logger.warning("fast_a_out_i/q CSR is not available")
                    return

                iq_power_full = i_value * i_value + q_value * q_value
                estimated_power_raw = iq_power_full >> FAST_IQ_POWER_SHIFT
                amplitude_a_raw = (
                    int(raw_values["err_calc_amplitude_signal_a_out"])
                    if "err_calc_amplitude_signal_a_out" in raw_values
                    else ""
                )
                amplitude_a = (
                    _cordic_raw_to_amplitude(
                        amplitude_a_raw,
                        csrmap.csr["err_calc_amplitude_signal_a_out"][2],
                    )
                    if amplitude_a_raw != ""
                    else ""
                )

                samples.append(
                    {
                        "timestamp_utc": datetime.utcnow().isoformat(
                            timespec="microseconds"
                        ),
                        "row_type": "sample",
                        "modulation_frequency_word": modulation_frequency_word,
                        "modulation_frequency_mhz": modulation_frequency_mhz,
                        "settle_time_s": settle_time,
                        "record_time_s": record_time,
                        "sample_interval_s": sample_interval,
                        "sample_index": sample_idx,
                        "elapsed_s": monotonic() - start_time,
                        "fast_a_out_i": i_value,
                        "fast_a_out_q": q_value,
                        "fast_a_out_i_adc_counts": i_value / (1 << FAST_IQ_SHIFT),
                        "fast_a_out_q_adc_counts": q_value / (1 << FAST_IQ_SHIFT),
                        "iq_power_full": iq_power_full,
                        "estimated_power_raw_from_iq": estimated_power_raw,
                        "estimated_power_from_iq": estimated_power_raw
                        / (1 << SIGNAL_FRAC_BITS),
                        "amplitude_signal_a_raw": amplitude_a_raw,
                        "amplitude_signal_a": amplitude_a,
                        "fast_a_out_i_rms_adc_counts": "",
                        "fast_a_out_q_rms_adc_counts": "",
                        "iq_magnitude_rms_adc_counts": "",
                    }
                )
                sample_idx += 1

                remaining = deadline - monotonic()
                if remaining > 0:
                    sleep(min(sample_interval, remaining))

            if not samples or not self._fast_a_iq_record_is_current(generation):
                return

            def average(key: str) -> float | str:
                values = [
                    float(row[key])
                    for row in samples
                    if row.get(key) not in ("", None)
                ]
                return sum(values) / len(values) if values else ""

            mean_i_square = (
                sum(float(row["fast_a_out_i"]) ** 2 for row in samples)
                / len(samples)
            )
            mean_q_square = (
                sum(float(row["fast_a_out_q"]) ** 2 for row in samples)
                / len(samples)
            )
            scale = 1 << FAST_IQ_SHIFT
            actual_record_time = monotonic() - start_time
            summary = {
                "timestamp_utc": datetime.utcnow().isoformat(
                    timespec="microseconds"
                ),
                "row_type": "average",
                "modulation_frequency_word": modulation_frequency_word,
                "modulation_frequency_mhz": modulation_frequency_mhz,
                "settle_time_s": settle_time,
                "record_time_s": record_time,
                "sample_interval_s": sample_interval,
                "sample_index": len(samples),
                "elapsed_s": actual_record_time,
                "fast_a_out_i": average("fast_a_out_i"),
                "fast_a_out_q": average("fast_a_out_q"),
                "fast_a_out_i_adc_counts": average("fast_a_out_i_adc_counts"),
                "fast_a_out_q_adc_counts": average("fast_a_out_q_adc_counts"),
                "iq_power_full": average("iq_power_full"),
                "estimated_power_raw_from_iq": average(
                    "estimated_power_raw_from_iq"
                ),
                "estimated_power_from_iq": average("estimated_power_from_iq"),
                "amplitude_signal_a_raw": average("amplitude_signal_a_raw"),
                "amplitude_signal_a": average("amplitude_signal_a"),
                "fast_a_out_i_rms_adc_counts": sqrt(mean_i_square) / scale,
                "fast_a_out_q_rms_adc_counts": sqrt(mean_q_square) / scale,
                "iq_magnitude_rms_adc_counts": sqrt(
                    mean_i_square + mean_q_square
                )
                / scale,
            }

            output_path = Path(output_dir)
            output_path.mkdir(parents=True, exist_ok=True)
            filename = (
                f"fast_a_iq_modfreq_{datetime.utcnow():%Y%m%d_%H%M%S_%f}.csv"
            )
            csv_path = output_path / filename

            fieldnames = [
                "timestamp_utc",
                "row_type",
                "modulation_frequency_word",
                "modulation_frequency_mhz",
                "settle_time_s",
                "record_time_s",
                "sample_interval_s",
                "sample_index",
                "elapsed_s",
                "fast_a_out_i",
                "fast_a_out_q",
                "fast_a_out_i_adc_counts",
                "fast_a_out_q_adc_counts",
                "iq_power_full",
                "estimated_power_raw_from_iq",
                "estimated_power_from_iq",
                "amplitude_signal_a_raw",
                "amplitude_signal_a",
                "fast_a_out_i_rms_adc_counts",
                "fast_a_out_q_rms_adc_counts",
                "iq_magnitude_rms_adc_counts",
            ]
            with csv_path.open("w", newline="") as csv_file:
                writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(samples)
                writer.writerow(summary)

            logger.info("Wrote fast_a_out_i/q record to %s", csv_path)
        except Exception:
            logger.exception("Failed to record fast_a_out_i/q")

    def exposed_get_scope_acquisition_status(self) -> dict[str, Any]:
        with self.scope_acquisition_status_lock:
            return dict(self.scope_acquisition_status)

    def _read_contiguous_capture_ddr(self) -> np.ndarray:
        byte_count = (
            CONTIGUOUS_CAPTURE_POINTS * CONTIGUOUS_CAPTURE_BYTES_PER_POINT
        )
        fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
        try:
            mapping = mmap.mmap(
                fd,
                byte_count,
                flags=mmap.MAP_SHARED,
                prot=mmap.PROT_READ,
                offset=CONTIGUOUS_CAPTURE_PHYS_ADDR,
            )
            try:
                return np.frombuffer(mapping, dtype="<u8").copy()
            finally:
                mapping.close()
        finally:
            os.close(fd)

    def exposed_capture_contiguous_scope(self) -> bytes:
        """Capture and return exactly 81920 sample-contiguous points.

        The control service pauses the normal BRAM acquisition before calling
        this method.  The hardware's accepted/written counters plus overflow
        and AXI response bits form the continuity contract.
        """

        required_csrs = (
            "continuous_capture_base_address",
            "continuous_capture_sample_count",
            "continuous_capture_start",
            "continuous_capture_status",
            "continuous_capture_samples_accepted",
            "continuous_capture_samples_written",
        )
        missing = [name for name in required_csrs if not _has_csr(name)]
        if missing:
            raise RuntimeError(
                "FPGA image does not support contiguous capture: "
                + ", ".join(missing)
            )
        if not self.pause_event.is_set():
            raise RuntimeError(
                "normal Scope acquisition must be paused for contiguous capture"
            )

        with self.scope_operation_lock:
            # The interrupted normal acquisition resets the legacy writer and
            # therefore the shared decimator.  Configure it without rearming,
            # then allow ample time for the averaging pipeline to settle.
            self._reset_scope_writer()
            self.red_pitaya.scope.data_decimation = DECIMATION
            self.red_pitaya.scope.average = True
            sleep(max(0.001, (4 * DECIMATION) / SCOPE_CLOCK_HZ))

            with self.csr_access_lock:
                self.csr.set(
                    "continuous_capture_base_address",
                    CONTIGUOUS_CAPTURE_PHYS_ADDR,
                )
                self.csr.set(
                    "continuous_capture_sample_count",
                    CONTIGUOUS_CAPTURE_POINTS,
                )
                self.csr.set("continuous_capture_start", 1)

            deadline = monotonic() + CONTIGUOUS_CAPTURE_TIMEOUT_S
            status = 0
            while monotonic() < deadline:
                status = self._csr_get("continuous_capture_status")
                if status & 0b00010:
                    break
                sleep(SCOPE_TRIGGER_POLL_INTERVAL_S)
            else:
                accepted = self._csr_get(
                    "continuous_capture_samples_accepted"
                )
                written = self._csr_get("continuous_capture_samples_written")
                raise ScopeAcquisitionTimeout(
                    "contiguous DDR capture timed out: "
                    f"status=0x{status:02x}, accepted={accepted}, "
                    f"written={written}"
                )

            accepted = self._csr_get("continuous_capture_samples_accepted")
            written = self._csr_get("continuous_capture_samples_written")
            overflow = bool(status & 0b00100)
            axi_error = bool(status & 0b01000)
            busy = bool(status & 0b00001)
            if (
                busy
                or overflow
                or axi_error
                or accepted != CONTIGUOUS_CAPTURE_POINTS
                or written != CONTIGUOUS_CAPTURE_POINTS
            ):
                raise ScopeAcquisitionError(
                    "contiguous DDR capture integrity check failed: "
                    f"status=0x{status:02x}, accepted={accepted}, "
                    f"written={written}"
                )

            frame = _build_contiguous_scope_frame(
                self._read_contiguous_capture_ddr(),
                decimation=DECIMATION,
            )
            frame["frame_metadata"].update(
                {
                    "samples_accepted": accepted,
                    "samples_written": written,
                    "fifo_overflow": overflow,
                    "axi_error": axi_error,
                }
            )
            return pickle.dumps(frame, protocol=pickle.HIGHEST_PROTOCOL)

    def exposed_return_data(self, last_hash: Optional[float]) -> tuple[
        bool,
        float | None,
        bool | None,
        bytes | None,
        float | None,
    ]:
        no_data_available = self.data_hash is None
        data_not_changed = self.data_hash == last_hash
        if data_not_changed or no_data_available or self.pause_event.is_set():
            return False, None, None, None, None
        else:
            return True, self.data_hash, self.data_was_raw, self.data, self.data_uuid

    def exposed_return_latest_state(
        self,
        last_version: int,
    ) -> tuple[
        bool,
        int,
        dict[str, int | float | None] | None,
        float | None,
    ]:
        with self.latest_state_lock:
            no_state_available = self.latest_state is None
            state_not_changed = self.latest_state_version == last_version
            if no_state_available or state_not_changed or self.pause_event.is_set():
                return (
                    False,
                    self.latest_state_version,
                    None,
                    self.latest_state_uuid,
                )
            return (
                True,
                self.latest_state_version,
                self.latest_state,
                self.latest_state_uuid,
            )

    def exposed_return_latest_state_pickled(
        self,
        last_version: int,
    ) -> tuple[bool, int, bytes | None, float | None]:
        (
            new_state_returned,
            latest_state_version,
            latest_state,
            latest_state_uuid,
        ) = self.exposed_return_latest_state(last_version)
        if not new_state_returned or latest_state is None:
            return (
                False,
                latest_state_version,
                None,
                latest_state_uuid,
            )
        return (
            True,
            latest_state_version,
            pickle.dumps(latest_state),
            latest_state_uuid,
        )

    def exposed_set_sweep_speed(self, speed):
        self.sweep_speed = speed

    def exposed_set_lock_status(self, locked: bool) -> None:
        self.locked = locked


    def exposed_set_fetch_additional_signals(self, fetch: bool) -> None:
        self.fetch_additional_signals = fetch

    def exposed_set_raw_acquisition(self, enabled: bool, decimation: int) -> None:
        if not isinstance(enabled, (bool, np.bool_)):
            raise TypeError("raw acquisition enabled flag must be boolean")
        if isinstance(decimation, bool) or not isinstance(
            decimation, (int, np.integer)
        ):
            raise TypeError("raw acquisition decimation exponent must be an integer")
        decimation = int(decimation)
        if not 0 <= decimation <= SCOPE_MAX_DECIMATION_EXPONENT:
            raise ValueError(
                "raw acquisition decimation exponent must be between 0 and "
                f"{SCOPE_MAX_DECIMATION_EXPONENT}"
            )

        mode = (
            ScopeAcquisitionMode.RAW_PSD
            if bool(enabled)
            else ScopeAcquisitionMode.DISPLAY
        )
        with self.scope_mode_lock:
            changed = (
                mode is not self.scope_acquisition_mode
                or decimation != self.raw_acquisition_decimation
            )
            self.scope_acquisition_mode = mode
            self.raw_acquisition_decimation = decimation
            if changed:
                self.scope_mode_generation += 1

        if changed:
            # A frame captured with the old mode must never be published under
            # the new parameter state.  The generation check also rejects an
            # in-flight frame if a caller changes mode without first pausing.
            self.data_hash = None
            self.data = None
            self.data_was_raw = False
            self._set_scope_acquisition_status(
                state="mode_switch_pending",
                healthy=True,
                mode=mode.value,
                raw_decimation_exponent=decimation,
                last_error=None,
            )

    def exposed_set_dual_channel(self, dual_channel):
        self.dual_channel = dual_channel

    def exposed_get_csr(self, key: str) -> int:
        return self._csr_get(key)

    def exposed_set_csr(self, key: str, value: int) -> None:
        self.csr_queue.append((key, value))
        self.slow_data_dirty = True

    def exposed_set_iir_csr(self, name: str, b: list[float], a: list[float]) -> None:
        self.csr_iir_queue.append((name, b, a))
        self.slow_data_dirty = True

    def exposed_stop_acquisition(self) -> None:
        self.stop_event.set()
        self.thread.join()
        # Power sample caching is disabled by default.
        # if self.power_samples:
        #     self.power_samples.clear()
        start_nginx()

    def exposed_pause_acquisition(self):
        self.pause_event.set()
        self._set_scope_acquisition_status(state="paused", healthy=True)
        self.data_hash = None
        self.data = None
        self._clear_latest_state()

    def exposed_continue_acquisition(self, uuid: Optional[float]) -> None:
        # resetting data here is not strictly required but we want to be on the safe
        # side
        self.data_hash = None
        self.data = None
        self._clear_latest_state()
        self.data_uuid = uuid
        self.skip_next_data_event.clear()
        self._set_scope_acquisition_status(
            state="resuming", healthy=True, last_error=None
        )
        self.pause_event.clear()

def flash_fpga():
    filepath = Path(__file__).resolve().parent / "gateware.bin"
    logger.info("Using fpgautil to deploy gateware.")
    subprocess.Popen(["/opt/redpitaya/bin/fpgautil", "-b", str(filepath)]).wait()


def start_nginx():
    subprocess.Popen(["systemctl", "start", "redpitaya_nginx.service"])


def stop_nginx():
    subprocess.Popen(["systemctl", "stop", "redpitaya_nginx.service"]).wait()
    subprocess.Popen(["systemctl", "stop", "redpitaya_scpi.service"]).wait()


if __name__ == "__main__":
    threaded_server = ThreadedServer(AcquisitionService(), port=ACQUISITION_PORT)
    logger.info(f"Starting AcquisitionService on port {ACQUISITION_PORT}")
    threaded_server.start()
