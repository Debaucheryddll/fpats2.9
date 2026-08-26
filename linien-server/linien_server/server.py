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

import _thread
import atexit
import logging
import pickle
from copy import copy
from pathlib import Path
from random import randint, random
from socket import socket
from threading import Event, Thread
from time import monotonic, sleep
from typing import Any, Callable

import numpy as np
import rpyc
from linien_common.common import (
    DECIMATION,
    ERROR_SIGNAL_Q10_FRACTIONAL_BITS,
    N_POINTS,
    SCOPE_CLOCK_HZ,
    check_plot_data,
)
from linien_common.communication import (
    LinienControlService,
    ParameterValues,
    pack,
    unpack,
)
from linien_common.config import SERVER_PORT
from linien_common.influxdb import InfluxDBCredentials, restore_credentials
from linien_server import __version__

from linien_server.influxdb import InfluxDBLogger
from linien_server.noise_analysis import PSDAcquisition
from linien_server.parameters import Parameters, restore_parameters, save_parameters
from linien_server.performance_stats import (
    PERFORMANCE_STATS_ENABLED,
    PerformanceStatsLogger,
)
from linien_server.registers import Registers
from rpyc.core.protocol import Connection
from rpyc.utils.server import ThreadedServer

from linien_server.tracking.tpfc_tracker import TPFCTrackerService

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)

DEFAULT_DATA_PUSH_SLEEP = 0.001
GUI_PUBLISH_RATE_HZ = 100.0
GUI_PUBLISH_TARGET_INTERVAL_S = 1.0 / GUI_PUBLISH_RATE_HZ
# The publisher loop also spends time in RPyC, pickle.loads(), and parameter
# callbacks. Sleeping for the full target interval measured about 74 Hz in practice.
GUI_PUBLISH_SLEEP_S = 0.007
PLOT_BATCH_INTERVAL_S = 0.02
PLOT_BATCH_MAX_SAMPLES = 32
STATS_AND_HISTORY_UPDATE_INTERVAL_S = 0.05
SIGNAL_STATS_ENABLED = False
INFLUXDB_LOGGING_ENABLED = False
CONNECTION_PERF_SLOW_RPC_LOG_THRESHOLD_S = 0.05
KALMAN_RUNTIME_RECORD_OUTPUT_DIR = Path("/data/testdata")


def _empty_kalman_runtime_recording_status() -> dict[str, Any]:
    return {
        "active": False,
        "path": None,
        "enqueued_rows": 0,
        "written_rows": 0,
        "dropped_rows": 0,
        "queued_rows": 0,
        "last_error": None,
    }


def _should_sleep_after_acquisition_poll(
    new_data_returned: bool,
    data_uuid: float | None,
    expected_uuid: float,
) -> bool:
    return (not new_data_returned) or data_uuid != expected_uuid


def _build_signal_stats(data_loaded: dict[str, Any]) -> dict[str, float]:
    stats = {}
    for signal_name, signal in data_loaded.items():
        if signal is None:
            continue
        try:
            signal_array = np.asarray(signal, dtype=float)
        except (TypeError, ValueError):
            continue
        if signal_array.size == 0 or not np.all(np.isfinite(signal_array)):
            continue
        stats[f"{signal_name}_mean"] = float(np.mean(signal_array))
        stats[f"{signal_name}_std"] = float(np.std(signal_array))
        stats[f"{signal_name}_max"] = float(np.max(signal_array))
        stats[f"{signal_name}_min"] = float(np.min(signal_array))
    return stats


class BaseService(rpyc.Service):
    """
    A service that provides functionality for seamless integration of parameter access
    on the client.
    """

    def __init__(self) -> None:
        self.parameters = Parameters()
        self.parameters = restore_parameters(self.parameters)
        atexit.register(save_parameters, self.parameters)
        self._uuid_mapping: dict[Connection, str] = {}

        influxdb_credentials = restore_credentials()
        self.influxdb_logger = InfluxDBLogger(
            influxdb_credentials,
            self.parameters,
            enabled=INFLUXDB_LOGGING_ENABLED,
        )

        self.stop_event = Event()
        self.stop_log_event = Event()

    def on_connect(self, conn: Connection) -> None:
        self._uuid_mapping[conn] = conn.root.uuid

    def on_disconnect(self, conn: Connection) -> None:
        uuid = self._uuid_mapping[conn]
        self.parameters.unregister_remote_listeners(uuid)

    def exposed_get_server_version(self) -> str:
        return __version__

    def exposed_get_param(self, param_name: str) -> bytes | ParameterValues:
        return pack(getattr(self.parameters, param_name).value)

    def exposed_set_param(
        self, param_name: str, value: bytes | ParameterValues
    ) -> None:
        getattr(self.parameters, param_name).value = unpack(value)

    def exposed_reset_param(self, param_name: str) -> None:
        getattr(self.parameters, param_name).reset()

    def exposed_init_parameter_sync(
        self, uuid: str
    ) -> list[tuple[str, Any, bool, bool, bool, bool]]:
        sync_started = monotonic()
        parameters = list(self.parameters.init_parameter_sync(uuid))
        logger.info(
            "CONN_PERF server init_parameter_sync uuid=%s count=%d elapsed_s=%.3f",
            uuid,
            len(parameters),
            monotonic() - sync_started,
        )
        return parameters

    def exposed_register_remote_listener(self, uuid: str, param_name: str) -> None:
        self.parameters.register_remote_listener(uuid, param_name)

    def exposed_register_remote_listeners(
        self, uuid: str, param_names: list[str]
    ) -> None:
        register_started = monotonic()
        for param_name in param_names:
            self.exposed_register_remote_listener(uuid, param_name)
        logger.info(
            "CONN_PERF server register_remote_listeners uuid=%s count=%d "
            "elapsed_s=%.3f",
            uuid,
            len(param_names),
            monotonic() - register_started,
        )

    def exposed_get_changed_parameters_queue(self, uuid: str) -> list[tuple[str, Any]]:
        queue_started = monotonic()
        queue = self.parameters.get_changed_parameters_queue(uuid)
        elapsed = monotonic() - queue_started
        if elapsed >= CONNECTION_PERF_SLOW_RPC_LOG_THRESHOLD_S:
            logger.warning(
                "CONN_PERF server changed_parameters_queue_slow uuid=%s "
                "count=%d elapsed_s=%.3f",
                uuid,
                len(queue),
                elapsed,
            )
        return queue

    def exposed_set_parameter_log(self, param_name: str, value: bool) -> None:
        if getattr(self.parameters, param_name).log != value:
            logger.debug(f"Setting log for {param_name} to {value}")
            getattr(self.parameters, param_name).log = value

    def exposed_get_parameter_log(self, param_name: str) -> bool:
        return getattr(self.parameters, param_name).log

    def exposed_update_influxdb_credentials(
        self, credentials: InfluxDBCredentials
    ) -> tuple[bool, str]:
        credentials = copy(credentials)
        (
            connection_succesful,
            message,
        ) = self.influxdb_logger.test_connection(credentials)
        if connection_succesful:
            self.influxdb_logger.credentials = credentials
            logger.info("InfluxDB credentials updated successfully")
        else:
            logger.info(f"InfluxDB credentials update failed. Error message: {message}")
        return connection_succesful, message

    def exposed_get_influxdb_credentials(self) -> InfluxDBCredentials:
        return self.influxdb_logger.credentials

    def exposed_start_logging(self, interval: float) -> bool:
        if not self.influxdb_logger.enabled:
            logger.info("InfluxDB logging is disabled")
            return False
        logger.info("Starting logging")
        return self.influxdb_logger.start_logging(interval)

    def exposed_stop_logging(self) -> None:
        logger.info("Stopping logging")
        self.influxdb_logger.stop_logging()

    def exposed_get_logging_status(self) -> bool:
        return not self.influxdb_logger.stop_event.is_set()


class RedPitayaControlService(BaseService, LinienControlService):
    """Control server that runs on the RP that provides high-level methods."""

    def __init__(self, host=None):
        init_started = monotonic()
        logger.info("CONN_PERF server control_init_start host=%s", host)
        self._cached_data = {}
        self.exposed_is_locked = None

        base_started = monotonic()
        super(RedPitayaControlService, self).__init__()
        logger.info(
            "CONN_PERF server base_service_init elapsed_s=%.3f",
            monotonic() - base_started,
        )

        registers_started = monotonic()
        self.registers = Registers(control=self, parameters=self.parameters, host=host)
        logger.info(
            "CONN_PERF server registers_init elapsed_s=%.3f",
            monotonic() - registers_started,
        )
        self.performance_stats = PerformanceStatsLogger(
            "server", enabled=PERFORMANCE_STATS_ENABLED
        )
        # Connect the acquisition loop to the parameters: Every received value is pushed
        # to `parameters.to_plot`.
        acquisition_started = monotonic()
        self.exposed_pause_acquisition()
        self.exposed_continue_acquisition()
        logger.info(
            "CONN_PERF server acquisition_resume elapsed_s=%.3f",
            monotonic() - acquisition_started,
        )

        # Start a timer that increases the `ping` parameter once per second. Its purpose
        # is to allow for periodic tasks on the server: just register an `on_change`
        # listener for this parameter.

        self.ping_thread = Thread(
            target=self._send_ping_loop, args=(self.stop_event,), daemon=True
        )
        self.data_pusher_thread = Thread(
            target=self._push_acquired_data_to_parameters,
            args=(self.stop_event,),
            daemon=True,
        )

        self.ping_thread.start()
        thread_start_started = monotonic()
        self.data_pusher_thread.start()
        logger.info(
            "CONN_PERF server data_pusher_thread_started elapsed_s=%.3f",
            monotonic() - thread_start_started,
        )

        self.exposed_write_registers()

        self.tracker_service = None
        self._last_kalman_recording_status = _empty_kalman_runtime_recording_status()
        logger.info(
            "CONN_PERF server control_init_total elapsed_s=%.3f",
            monotonic() - init_started,
        )
        logger.info("TPFC Kalman Tracker Service 未自动启动，等待显式启动。")

    def _send_ping_loop(self, stop_event: Event):
        MAX_PING = 3
        while not stop_event.is_set():
            self.parameters.ping.value += 1
            if self.parameters.ping.value <= MAX_PING:
                logger.debug(f"Ping  {self.parameters.ping.value}")
                if self.parameters.ping.value == MAX_PING:
                    logger.debug("Further pings will be suppressed")
            sleep(1)

    def _build_kalman_runtime_status(
        self,
    ) -> dict[str, bool | float | str | None]:
        tracker = getattr(self, "tracker_service", None)
        is_alive = getattr(tracker, "is_alive", lambda: False)
        running = bool(tracker is not None and is_alive())
        status: dict[str, bool | float | str | None] = {
            "kalman_running": running,
            "kalman_measurement_mode": None,
            "kalman_input_time_offset_fs": None,
            "kalman_estimated_time_offset_fs": None,
            "kalman_time_uncertainty_fs": None,
        }
        if not running or tracker is None:
            return status

        kf = getattr(tracker, "kf", None)
        measurement_mode = getattr(kf, "measurement_mode", None)
        if measurement_mode is not None:
            status["kalman_measurement_mode"] = measurement_mode

        get_diagnostics = getattr(
            tracker,
            "get_kalman_runtime_diagnostics",
            None,
        )
        if get_diagnostics is None:
            return status

        diagnostics = get_diagnostics()
        if diagnostics is None:
            return status

        status.update(
            {
                "kalman_input_time_offset_fs": (
                    diagnostics.input_time_offset_fs
                ),
                "kalman_estimated_time_offset_fs": (
                    diagnostics.estimated_time_offset_fs
                ),
                "kalman_time_uncertainty_fs": (
                    diagnostics.time_uncertainty_fs
                ),
            }
        )
        return status

    def _merge_kalman_runtime_status(
        self,
        data_loaded: dict[str, Any],
    ) -> dict[str, Any]:
        data_with_kalman_status = dict(data_loaded)
        data_with_kalman_status.update(self._build_kalman_runtime_status())
        return data_with_kalman_status

    def _push_acquired_data_to_parameters(self, stop_event: Event):
        pusher_started = monotonic()
        first_to_plot_logged = False
        last_hash = None
        last_latest_state_version = 0
        last_stats_and_history_update = 0.0
        while not stop_event.is_set():
            self.performance_stats.count("loop_iterations")
            # When a parameter is changed, `pause_acquisition` is set. This means that
            # the we should skip new data until we are sure that it was recorded with
            # the new settings.
            if self.parameters.pause_acquisition.value:
                self.performance_stats.flush_if_due()
                sleep(DEFAULT_DATA_PUSH_SLEEP)
                continue

            return_data_start = monotonic()
            (
                new_frame_returned,
                new_hash,
                data_was_raw,
                frame_pickled,
                frame_uuid,
            ) = self.registers.acquisition.exposed_return_data(last_hash)
            self.performance_stats.duration(
                "return_data", monotonic() - return_data_start
            )
            if new_frame_returned:
                self.performance_stats.count("return_data_new")
                last_hash = new_hash

            frame_matches_current_settings = (
                new_frame_returned
                and frame_uuid == self.data_uuid
                and frame_pickled is not None
            )
            raw_mode = bool(self.parameters.acquisition_raw_enabled.value)
            if frame_matches_current_settings and data_was_raw and raw_mode:
                self.parameters.acquisition_raw_data.value = frame_pickled
                self.performance_stats.count("raw_data_updates")
            elif frame_matches_current_settings and not data_was_raw and not raw_mode:
                self.parameters.to_plot.value = frame_pickled
                self.performance_stats.count("to_plot_updates")
                if not first_to_plot_logged:
                    first_to_plot_logged = True
                    logger.info(
                        "CONN_PERF server first_scope_frame_publish "
                        "elapsed_since_pusher_start_s=%.3f "
                        "return_data_s=%.6f payload_bytes=%s",
                        monotonic() - pusher_started,
                        monotonic() - return_data_start,
                        len(frame_pickled),
                    )

            return_latest_state_start = monotonic()
            return_latest_state_pickled = getattr(
                self.registers.acquisition,
                "exposed_return_latest_state_pickled",
                None,
            )
            data_loaded = None
            scalar_state_pickled = None
            if return_latest_state_pickled is not None:
                (
                    new_scalar_state_returned,
                    last_latest_state_version,
                    scalar_state_pickled,
                    scalar_state_uuid,
                ) = return_latest_state_pickled(last_latest_state_version)
                if (
                    new_scalar_state_returned
                    and scalar_state_pickled is not None
                ):
                    pickle_start = monotonic()
                    data_loaded = pickle.loads(scalar_state_pickled)
                    self.performance_stats.duration(
                        "pickle_loads", monotonic() - pickle_start
                    )
            else:
                (
                    new_scalar_state_returned,
                    last_latest_state_version,
                    data_loaded,
                    scalar_state_uuid,
                ) = self.registers.acquisition.exposed_return_latest_state(
                    last_latest_state_version
                )
            self.performance_stats.duration(
                "return_latest_state", monotonic() - return_latest_state_start
            )
            if new_scalar_state_returned:
                self.performance_stats.count("return_latest_state_new")

            scalar_state_matches_current_settings = (
                new_scalar_state_returned
                and scalar_state_uuid == self.data_uuid
                and isinstance(data_loaded, dict)
                and check_plot_data(data_loaded)
            )
            if scalar_state_matches_current_settings:
                data_loaded = self._merge_kalman_runtime_status(data_loaded)
                pickle_start = monotonic()
                scalar_state_pickled = pickle.dumps(data_loaded)
                self.performance_stats.duration(
                    "pickle_dumps", monotonic() - pickle_start
                )
                self.parameters.acquisition_scalar_state.value = scalar_state_pickled
                self.performance_stats.count("scalar_state_updates")

                now = monotonic()
                if (
                    now - last_stats_and_history_update
                    >= STATS_AND_HISTORY_UPDATE_INTERVAL_S
                ):
                    last_stats_and_history_update = now
                    if SIGNAL_STATS_ENABLED:
                        self.parameters.signal_stats.value = _build_signal_stats(
                            data_loaded
                        )
                        self.performance_stats.count("signal_stats_updates")
            self.performance_stats.flush_if_due()
            sleep(GUI_PUBLISH_SLEEP_S)

    def _build_kalman_params(self) -> dict:
        """Assemble Kalman filter parameters from ``self.parameters``."""

        kal = self.parameters

        initial_state = [
            kal.tpfc_kalman_init_t.value,
            kal.tpfc_kalman_init_f.value,
            kal.tpfc_kalman_init_d.value,
        ]

        initial_cov_diag = [
            kal.tpfc_kalman_init_cov_t.value,
            kal.tpfc_kalman_init_cov_f.value,
            kal.tpfc_kalman_init_cov_d.value,
        ]

        return dict(
            dt=kal.tpfc_kalman_dt.value,
            process_noise_std_t=kal.tpfc_kalman_proc_noise_t.value,
            process_noise_std_f=kal.tpfc_kalman_proc_noise_f.value,
            process_noise_std_drift=kal.tpfc_kalman_proc_noise_drift.value,
            base_measurement_noise_std=kal.tpfc_kalman_meas_noise_base.value,
            fade_measurement_noise_std=kal.tpfc_kalman_meas_noise_fade.value,
            power_threshold=kal.tpfc_kalman_power_threshold.value,
            initial_state=initial_state,
            initial_covariance_diag=initial_cov_diag,
        )

    def _start_tpfc_tracker(self) -> None:
        """(Re)start the TPFC Kalman tracker thread with current parameters."""

        if self.tracker_service is not None and self.tracker_service.is_alive():
            logger.info("已有 TPFC Kalman Tracker 线程在运行，先停止后重启。")
            self._stop_tpfc_tracker()

        try:
            kalman_params = self._build_kalman_params()
            loop_interval = kalman_params.get("dt", 0.001) or 0.001

            self.tracker_service = TPFCTrackerService(
                device=self.registers,
                kalman_params=kalman_params,
                loop_interval_s=loop_interval,
                runtime_recording_output_dir=(KALMAN_RUNTIME_RECORD_OUTPUT_DIR),
            )
            self.tracker_service.daemon = True
            self.tracker_service.start()
            logger.info(
                "TPFC Kalman Tracker Service 启动成功 (loop_interval=%ss)",
                loop_interval,
            )
        except Exception:
            logger.exception("TPFC Kalman Tracker Service 启动失败")
            self.tracker_service = None

    def _stop_tpfc_tracker(self) -> None:
        """Stop the tracker thread if it is running."""

        if self.tracker_service is None:
            return

        tracker = self.tracker_service
        if tracker.is_alive():
            logger.info("正在停止 TPFC Kalman Tracker Service...")
            tracker.stop()
            tracker.join()
            logger.info("TPFC Kalman Tracker Service 已停止。")

        self._last_kalman_recording_status = tracker.get_runtime_recording_status()
        self.tracker_service = None

    def _task_running(self):
        return self.parameters.task.value is not None

    def exposed_write_registers(self) -> None:
        """Sync the parameters with the FPGA registers."""
        write_started = monotonic()
        self.registers.write_registers()
        elapsed = monotonic() - write_started
        if elapsed >= CONNECTION_PERF_SLOW_RPC_LOG_THRESHOLD_S:
            logger.warning(
                "CONN_PERF server write_registers_slow elapsed_s=%.3f",
                elapsed,
            )
        else:
            logger.info("CONN_PERF server write_registers elapsed_s=%.3f", elapsed)

    def exposed_start_psd_acquisition(self):
        if not self._task_running():
            self.parameters.task.value = PSDAcquisition(self, self.parameters)
            self.parameters.task.value.run()

    def exposed_start_sweep(self):
        self.exposed_pause_acquisition()
        self.parameters.combined_offset.value = 0
        self.parameters.lock.value = False
        self.exposed_write_registers()
        self.exposed_continue_acquisition()

    def exposed_start_tpfc_tracker(self) -> None:
        """Explicitly start the TPFC Kalman tracker thread."""
        self._start_tpfc_tracker()

    def exposed_stop_tpfc_tracker(self) -> None:
        """Explicitly stop the TPFC Kalman tracker thread."""
        self._stop_tpfc_tracker()

    def exposed_get_kalman_runtime_recording_status(self) -> dict[str, Any]:
        """Return the current or most recently completed CSV recording status."""

        tracker = self.tracker_service
        if tracker is not None:
            return tracker.get_runtime_recording_status()
        return dict(
            getattr(
                self,
                "_last_kalman_recording_status",
                _empty_kalman_runtime_recording_status(),
            )
        )

    def exposed_start_amplitude_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.registers.acquisition.exposed_start_amplitude_ab_recording()

    def exposed_stop_amplitude_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.registers.acquisition.exposed_stop_amplitude_ab_recording()

    def exposed_get_amplitude_ab_recording_status(
        self,
    ) -> dict[str, str | bool | float | None]:
        return (
            self.registers.acquisition.exposed_get_amplitude_ab_recording_status()
        )

    def exposed_get_scope_acquisition_status(self) -> dict[str, Any]:
        return self.registers.acquisition.exposed_get_scope_acquisition_status()

    def exposed_capture_contiguous_scope(self) -> bytes:
        was_paused = bool(self.parameters.pause_acquisition.value)
        self.exposed_pause_acquisition()
        try:
            return self.registers.acquisition.exposed_capture_contiguous_scope()
        finally:
            if not was_paused:
                self.exposed_continue_acquisition()

    def exposed_start_power_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_start_amplitude_ab_recording()

    def exposed_stop_power_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_stop_amplitude_ab_recording()

    def exposed_get_power_ab_recording_status(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_get_amplitude_ab_recording_status()

    def exposed_start_lock(self):
        self.exposed_pause_acquisition()
        self.parameters.lock.value = True
        self.exposed_write_registers()
        self.exposed_continue_acquisition()

    def exposed_shutdown(self):

        self._stop_tpfc_tracker()
        self.stop_event.set()
        self.ping_thread.join()
        self.data_pusher_thread.join()
        self.registers.acquisition.exposed_stop_acquisition()
        # FIXME: hacky way to trigger atexit handlers for saving parameters
        _thread.interrupt_main()
        raise SystemExit()

    def exposed_pause_acquisition(self):
        """
        Pause continuous acquisition. Call this before changing a parameter that alters
        the error / control signal. This way, no inconsistent signals reach the
        application. After setting the new parameter values, call
        `continue_acquisition`.
        """
        self.parameters.pause_acquisition.value = True
        self.data_uuid = random()
        self.registers.acquisition.exposed_pause_acquisition()

    def exposed_continue_acquisition(self):
        """
        Continue acquisition after a short delay, when we are sure that the new
        parameters values have been written to the FPGA and that data that is now
        recorded is recorded with the correct parameters.
        """
        self.parameters.pause_acquisition.value = False
        self.registers.acquisition.exposed_continue_acquisition(self.data_uuid)

    def exposed_set_csr_direct(self, key: str, value: int) -> None:
        """
        Directly sets a CSR register. This method is intended for debugging. Normally,
        the FPGA should be controlled via manipulation of parameters.
        """
        self.registers.set(key, value)


class FakeRedPitayaControlService(BaseService, LinienControlService):
    def __init__(self):
        super().__init__()
        self.exposed_is_locked = None

        self.random_data_thread = Thread(
            target=self._write_random_data_to_parameters_loop,
            args=(self.stop_event,),
            daemon=True,
        )
        self.random_data_thread.start()

    def _write_random_data_to_parameters_loop(self, stop_event: Event):
        while not stop_event.is_set():
            max_ = randint(0, 8191)

            def gen():
                return np.array([randint(-max_, max_) for _ in range(N_POINTS)])

            error_signal = gen().astype(np.int16)
            amplitude_signal_a = np.abs(gen()).astype(np.float64)
            amplitude_signal_b = np.abs(gen()).astype(np.float64)
            self.parameters.to_plot.value = pickle.dumps(
                {
                    "error_signal": error_signal,
                    "amplitude_signal_a": amplitude_signal_a,
                    "amplitude_signal_b": amplitude_signal_b,
                    "auxiliary_signal": np.zeros(N_POINTS, dtype=np.int16),
                    "frame_metadata": {
                        "frame_type": "display",
                        "sequence": 0,
                        "point_count": N_POINTS,
                        "decimation": DECIMATION,
                        "sample_interval_s": DECIMATION / SCOPE_CLOCK_HZ,
                        "trigger_source": "fake",
                        "timestamp_utc": None,
                        "error_fractional_bits": (
                            ERROR_SIGNAL_Q10_FRACTIONAL_BITS
                        ),
                    },
                }
            )
            self.parameters.acquisition_scalar_state.value = pickle.dumps(
                {
                    "error_signal": int(np.mean(error_signal)),
                    "amplitude_signal_a": float(np.mean(amplitude_signal_a)),
                    "amplitude_signal_b": float(np.mean(amplitude_signal_b)),
                }
            )
            sleep(0.001)

    def exposed_write_registers(self):
        pass

    def exposed_start_amplitude_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return {"running": True, "path": None, "rate_hz": None}

    def exposed_stop_amplitude_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return {"running": False, "path": None, "rate_hz": None}

    def exposed_get_amplitude_ab_recording_status(
        self,
    ) -> dict[str, str | bool | float | None]:
        return {"running": False, "path": None, "rate_hz": None}

    def exposed_get_kalman_runtime_recording_status(self) -> dict[str, Any]:
        return _empty_kalman_runtime_recording_status()

    def exposed_get_scope_acquisition_status(self) -> dict[str, Any]:
        return {
            "state": "fake",
            "healthy": True,
            "consecutive_failures": 0,
            "last_error": None,
        }

    def exposed_capture_contiguous_scope(self) -> bytes:
        point_count = 81920
        sample_interval_s = DECIMATION / SCOPE_CLOCK_HZ
        frame = {
            "amplitude_signal_a": np.zeros(point_count),
            "amplitude_signal_b": np.zeros(point_count),
            "error_signal": np.zeros(point_count, dtype=np.int16),
            "auxiliary_signal": np.zeros(point_count, dtype=np.int16),
            "frame_metadata": {
                "frame_type": "contiguous_capture",
                "point_count": point_count,
                "decimation": DECIMATION,
                "sample_interval_s": sample_interval_s,
                "continuity_verified": True,
                "trigger_source": "fake",
            },
        }
        return pickle.dumps(frame, protocol=pickle.HIGHEST_PROTOCOL)

    def exposed_start_power_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_start_amplitude_ab_recording()

    def exposed_stop_power_ab_recording(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_stop_amplitude_ab_recording()

    def exposed_get_power_ab_recording_status(
        self,
    ) -> dict[str, str | bool | float | None]:
        return self.exposed_get_amplitude_ab_recording_status()

    def exposed_shutdown(self):
        raise SystemExit()

    def exposed_pause_acquisition(self):
        pass

    def exposed_continue_acquisition(self):
        pass


def run_threaded_server(
    control: BaseService,
    authenticator: Callable[[socket], tuple[socket, None]],
) -> None:
    """Run a (Fake)RedPitayaControlService in a threaded server."""
    if isinstance(control, FakeRedPitayaControlService):
        logger.info("Starting fake server")
    else:
        logger.info("Starting server.")

    thread = ThreadedServer(
        control,
        port=SERVER_PORT,
        authenticator=authenticator,
        protocol_config={"allow_pickle": True, "allow_public_attrs": True},
    )
    thread.start()
