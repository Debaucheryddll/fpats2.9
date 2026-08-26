import sys
import types
import unittest
import pickle
from pathlib import Path
from threading import Event
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(PROJECT_ROOT / "linien-common"))
sys.path.append(str(PROJECT_ROOT / "linien-server"))

fake_importlib_metadata = types.ModuleType("importlib_metadata")
fake_importlib_metadata.version = lambda _name: "0.0.test"
sys.modules.setdefault("importlib_metadata", fake_importlib_metadata)

fake_appdirs = types.ModuleType("appdirs")


class FakeAppDirs:
    def __init__(self, _app_name):
        self.user_data_dir = str(PROJECT_ROOT / ".tmp_test_appdirs")


fake_appdirs.AppDirs = FakeAppDirs
sys.modules.setdefault("appdirs", fake_appdirs)

from linien_common.common import DISPLAY_FRAME_POINTS

fake_rpyc = types.ModuleType("rpyc")
fake_rpyc.Service = object
fake_rpyc.connect = lambda *_args, **_kwargs: None
fake_core_protocol = types.ModuleType("rpyc.core.protocol")
fake_core_protocol.Connection = object
fake_utils = types.ModuleType("rpyc.utils")
fake_utils_authenticators = types.ModuleType("rpyc.utils.authenticators")
fake_utils_authenticators.AuthenticationError = RuntimeError
fake_utils_server = types.ModuleType("rpyc.utils.server")
fake_utils_server.ThreadedServer = object
sys.modules.setdefault("rpyc", fake_rpyc)
sys.modules.setdefault("rpyc.core.protocol", fake_core_protocol)
sys.modules.setdefault("rpyc.utils", fake_utils)
sys.modules.setdefault("rpyc.utils.authenticators", fake_utils_authenticators)
sys.modules.setdefault("rpyc.utils.server", fake_utils_server)

fake_influxdb_common = types.ModuleType("linien_common.influxdb")


class FakeInfluxDBCredentials:
    pass


fake_influxdb_common.InfluxDBCredentials = FakeInfluxDBCredentials
fake_influxdb_common.restore_credentials = lambda: FakeInfluxDBCredentials()
sys.modules.setdefault("linien_common.influxdb", fake_influxdb_common)

fake_influxdb_server = types.ModuleType("linien_server.influxdb")
fake_influxdb_server.InfluxDBLogger = object
sys.modules.setdefault("linien_server.influxdb", fake_influxdb_server)

fake_noise_analysis = types.ModuleType("linien_server.noise_analysis")
fake_noise_analysis.PSDAcquisition = object
sys.modules.setdefault("linien_server.noise_analysis", fake_noise_analysis)

fake_iir_coeffs = sys.modules.get(
    "linien_server.iir_coeffs", types.ModuleType("linien_server.iir_coeffs")
)
fake_iir_coeffs.make_filter = lambda *_args, **_kwargs: ([1], [1])
fake_iir_coeffs.get_params = lambda b, _a, _shift, _width: (b, [], {})
sys.modules["linien_server.iir_coeffs"] = fake_iir_coeffs

fake_pyrp3_board = types.ModuleType("pyrp3.board")


class FakeRedPitaya:
    pass


fake_pyrp3_board.RedPitaya = FakeRedPitaya
fake_pyrp3_instrument = types.ModuleType("pyrp3.instrument")


class FakeTriggerSource:
    ext_posedge = object()


fake_pyrp3_instrument.TriggerSource = FakeTriggerSource
sys.modules.setdefault("pyrp3.board", fake_pyrp3_board)
sys.modules.setdefault("pyrp3.instrument", fake_pyrp3_instrument)

import linien_server.acquisition as acquisition
import linien_server.server as server_module
from linien_server.acquisition import CSR_MONITOR_INTERVAL_S, _csr_monitor_due
from linien_server.server import (
    RedPitayaControlService,
    _should_sleep_after_acquisition_poll,
)


class FakePerformanceStats:
    def __init__(self):
        self.counts = []
        self.durations = []
        self.flushes = 0

    def count(self, name, amount=1):
        self.counts.append((name, amount))

    def duration(self, name, seconds):
        self.durations.append((name, seconds))

    def flush_if_due(self):
        self.flushes += 1
        return False


def make_display_frame_payload():
    return pickle.dumps(
        {
            "error_signal": [0] * DISPLAY_FRAME_POINTS,
            "amplitude_signal_a": [1.0] * DISPLAY_FRAME_POINTS,
            "amplitude_signal_b": [2.0] * DISPLAY_FRAME_POINTS,
            "auxiliary_signal": [0] * DISPLAY_FRAME_POINTS,
            "frame_metadata": {
                "frame_type": "display",
                "point_count": DISPLAY_FRAME_POINTS,
                "decimation": 8,
                "sample_interval_s": 8 / 125_000_000,
                "error_fractional_bits": 10,
            },
        }
    )


class FakeLatestStateAcquisition:
    def __init__(self, state, uuid):
        self.state = state
        self.uuid = uuid
        self.frame_payload = make_display_frame_payload()
        self.return_latest_state_calls = 0
        self.return_data_calls = 0

    def exposed_return_latest_state(self, last_version):
        self.return_latest_state_calls += 1
        if last_version == 0:
            return True, 1, self.state, self.uuid
        return False, 1, None, self.uuid

    def exposed_return_data(self, last_hash):
        self.return_data_calls += 1
        if last_hash is None:
            return True, 123.0, False, self.frame_payload, self.uuid
        return False, None, None, None, None


class FakeRawAcquisition:
    def __init__(self, payload, uuid):
        self.payload = payload
        self.uuid = uuid
        self.state = {"error_signal": 12, "amplitude_signal": 3.5}
        self.return_latest_state_calls = 0
        self.return_data_calls = 0

    def exposed_return_latest_state(self, last_version):
        self.return_latest_state_calls += 1
        if last_version == 0:
            return True, 1, self.state, self.uuid
        return False, 1, None, self.uuid

    def exposed_return_data(self, last_hash):
        self.return_data_calls += 1
        if last_hash is None:
            return True, 123.0, True, self.payload, self.uuid
        return False, None, None, None, None


class FakePickledLatestStateAcquisition:
    def __init__(self, state, uuid):
        self.payload = pickle.dumps(state)
        self.uuid = uuid
        self.frame_payload = make_display_frame_payload()
        self.return_latest_state_pickled_calls = 0
        self.return_latest_state_calls = 0
        self.return_data_calls = 0

    def exposed_return_latest_state_pickled(self, last_version):
        self.return_latest_state_pickled_calls += 1
        if last_version == 0:
            return True, 1, self.payload, self.uuid
        return False, 1, None, self.uuid

    def exposed_return_latest_state(self, _last_version):
        self.return_latest_state_calls += 1
        raise AssertionError("server should prefer the pickled latest_state API")

    def exposed_return_data(self, last_hash):
        self.return_data_calls += 1
        if last_hash is None:
            return True, 123.0, False, self.frame_payload, self.uuid
        return False, None, None, None, None


class FakeKalmanTracker:
    def __init__(self, diagnostics, recording_status=None):
        self.diagnostics = diagnostics
        self.recording_status = recording_status
        self.kf = SimpleNamespace(measurement_mode="normal")

    def is_alive(self):
        return True

    def get_kalman_runtime_diagnostics(self):
        return self.diagnostics

    def get_runtime_recording_status(self):
        return self.recording_status


KALMAN_STOPPED_STATUS = {
    "kalman_running": False,
    "kalman_measurement_mode": None,
    "kalman_input_time_offset_fs": None,
    "kalman_estimated_time_offset_fs": None,
    "kalman_time_uncertainty_fs": None,
}


def with_kalman_stopped_status(state):
    data = dict(state)
    data.update(KALMAN_STOPPED_STATUS)
    return data


def make_one_iteration_service(fake_acquisition, raw_enabled=False):
    service = object.__new__(RedPitayaControlService)
    service.data_uuid = 456.0
    service.registers = SimpleNamespace(acquisition=fake_acquisition)
    service.tracker_service = None
    service.performance_stats = FakePerformanceStats()
    service.parameters = SimpleNamespace(
        pause_acquisition=SimpleNamespace(value=False),
        acquisition_raw_enabled=SimpleNamespace(value=raw_enabled),
        acquisition_raw_data=SimpleNamespace(value=None),
        to_plot=SimpleNamespace(value=None),
        acquisition_scalar_state=SimpleNamespace(value=None),
        signal_stats=SimpleNamespace(value=None),
        control_signal_history=SimpleNamespace(value={"times": [], "values": []}),
        monitor_signal_history=SimpleNamespace(value={"times": [], "values": []}),
        control_signal_history_length=SimpleNamespace(value=600),
    )
    return service


class ServerLoadSheddingTest(unittest.TestCase):
    def test_kalman_recording_status_reports_active_and_last_session(self):
        active_status = {
            "active": True,
            "path": "/data/testdata/kalman_runtime_active.csv",
            "enqueued_rows": 12,
            "written_rows": 10,
            "dropped_rows": 0,
            "queued_rows": 2,
            "last_error": None,
        }
        service = object.__new__(RedPitayaControlService)
        service.tracker_service = FakeKalmanTracker(
            diagnostics=None,
            recording_status=active_status,
        )

        self.assertEqual(
            service.exposed_get_kalman_runtime_recording_status(),
            active_status,
        )

        completed_status = dict(active_status, active=False, queued_rows=0)
        service.tracker_service = None
        service._last_kalman_recording_status = completed_status
        self.assertEqual(
            service.exposed_get_kalman_runtime_recording_status(),
            completed_status,
        )

    def test_server_sleeps_when_no_acquisition_data_is_available(self):
        self.assertTrue(
            _should_sleep_after_acquisition_poll(
                new_data_returned=False,
                data_uuid=None,
                expected_uuid=123.0,
            )
        )

    def test_server_sleeps_when_acquisition_uuid_is_stale(self):
        self.assertTrue(
            _should_sleep_after_acquisition_poll(
                new_data_returned=True,
                data_uuid=456.0,
                expected_uuid=123.0,
            )
        )
        self.assertFalse(
            _should_sleep_after_acquisition_poll(
                new_data_returned=True,
                data_uuid=123.0,
                expected_uuid=123.0,
            )
        )

    def test_csr_monitor_interval_targets_three_hundred_hz(self):
        self.assertAlmostEqual(CSR_MONITOR_INTERVAL_S, 1.0 / 300.0)
        self.assertFalse(_csr_monitor_due(last_read=1.0, now=1.003))
        self.assertTrue(_csr_monitor_due(last_read=1.0, now=1.0 + 1.0 / 300.0))

    def test_gui_publish_sleep_is_tuned_for_one_hundred_hz_effective_rate(self):
        self.assertEqual(server_module.GUI_PUBLISH_RATE_HZ, 100.0)
        self.assertAlmostEqual(server_module.GUI_PUBLISH_TARGET_INTERVAL_S, 0.01)
        self.assertAlmostEqual(server_module.GUI_PUBLISH_SLEEP_S, 0.007)

    def test_power_samples_runtime_cache_is_disabled(self):
        self.assertFalse(hasattr(acquisition, "MAX_POWER_SAMPLES"))
        self.assertFalse(hasattr(acquisition, "_append_power_sample"))

    def test_normal_gui_publishes_scope_frame_and_separate_scalar_state(self):
        state = {
            "error_signal": 12,
            "amplitude_signal": 3.5,
            "amplitude_signal_a": 2.0,
            "amplitude_signal_b": 1.5,
        }
        fake_acquisition = FakeLatestStateAcquisition(state, uuid=456.0)
        service = make_one_iteration_service(fake_acquisition)
        stop_event = Event()
        original_sleep = server_module.sleep
        sleep_calls = []

        def stop_after_first_iteration(seconds):
            sleep_calls.append(seconds)
            stop_event.set()

        server_module.sleep = stop_after_first_iteration
        try:
            service._push_acquired_data_to_parameters(stop_event)
        finally:
            server_module.sleep = original_sleep

        self.assertEqual(fake_acquisition.return_latest_state_calls, 1)
        self.assertEqual(fake_acquisition.return_data_calls, 1)
        self.assertEqual(
            service.parameters.to_plot.value,
            fake_acquisition.frame_payload,
        )
        self.assertEqual(
            pickle.loads(service.parameters.acquisition_scalar_state.value),
            with_kalman_stopped_status(state),
        )
        self.assertIsNone(service.parameters.signal_stats.value)
        self.assertIn(
            ("return_latest_state_new", 1), service.performance_stats.counts
        )
        self.assertIn(
            "return_latest_state",
            [name for name, _seconds in service.performance_stats.durations],
        )
        self.assertEqual(sleep_calls, [server_module.GUI_PUBLISH_SLEEP_S])

    def test_normal_gui_publishing_prefers_pickled_latest_state_api(self):
        state = {
            "error_signal": 12,
            "amplitude_signal": 3.5,
            "amplitude_signal_a": 2.0,
            "amplitude_signal_b": 1.5,
        }
        fake_acquisition = FakePickledLatestStateAcquisition(state, uuid=456.0)
        service = make_one_iteration_service(fake_acquisition)
        stop_event = Event()
        original_sleep = server_module.sleep

        def stop_after_first_iteration(_seconds):
            stop_event.set()

        server_module.sleep = stop_after_first_iteration
        try:
            service._push_acquired_data_to_parameters(stop_event)
        finally:
            server_module.sleep = original_sleep

        self.assertEqual(fake_acquisition.return_latest_state_pickled_calls, 1)
        self.assertEqual(fake_acquisition.return_latest_state_calls, 0)
        self.assertEqual(fake_acquisition.return_data_calls, 1)
        self.assertEqual(service.parameters.to_plot.value, fake_acquisition.frame_payload)
        self.assertEqual(
            pickle.loads(service.parameters.acquisition_scalar_state.value),
            with_kalman_stopped_status(state),
        )

    def test_normal_gui_publishing_leaves_signal_stats_disabled(self):
        state = {
            "error_signal": 12,
            "amplitude_signal": 3.5,
            "control_signal": None,
        }
        fake_acquisition = FakeLatestStateAcquisition(state, uuid=456.0)
        service = make_one_iteration_service(fake_acquisition)
        stop_event = Event()
        original_sleep = server_module.sleep

        def stop_after_first_iteration(_seconds):
            stop_event.set()

        server_module.sleep = stop_after_first_iteration
        try:
            service._push_acquired_data_to_parameters(stop_event)
        finally:
            server_module.sleep = original_sleep

        self.assertEqual(
            pickle.loads(service.parameters.acquisition_scalar_state.value),
            with_kalman_stopped_status(state),
        )
        self.assertIsNone(service.parameters.signal_stats.value)

    def test_normal_gui_publishing_merges_kalman_runtime_diagnostics(self):
        state = {
            "error_signal": 12,
            "amplitude_signal": 3.5,
        }
        diagnostics = SimpleNamespace(
            input_time_offset_fs=-3.25,
            estimated_time_offset_fs=-2.5,
            time_uncertainty_fs=0.75,
        )
        fake_acquisition = FakeLatestStateAcquisition(state, uuid=456.0)
        service = make_one_iteration_service(fake_acquisition)
        service.tracker_service = FakeKalmanTracker(diagnostics)
        stop_event = Event()
        original_sleep = server_module.sleep

        def stop_after_first_iteration(_seconds):
            stop_event.set()

        server_module.sleep = stop_after_first_iteration
        try:
            service._push_acquired_data_to_parameters(stop_event)
        finally:
            server_module.sleep = original_sleep

        published = pickle.loads(
            service.parameters.acquisition_scalar_state.value
        )
        self.assertTrue(published["kalman_running"])
        self.assertEqual(published["kalman_measurement_mode"], "normal")
        self.assertEqual(published["kalman_input_time_offset_fs"], -3.25)
        self.assertEqual(published["kalman_estimated_time_offset_fs"], -2.5)
        self.assertEqual(published["kalman_time_uncertainty_fs"], 0.75)

    def test_raw_publishing_also_keeps_low_speed_state_live(self):
        raw_payload = pickle.dumps(
            {
                "error_signal_q10": [0],
                "frame_metadata": {"frame_type": "raw_psd"},
            }
        )
        fake_acquisition = FakeRawAcquisition(raw_payload, uuid=456.0)
        service = make_one_iteration_service(fake_acquisition, raw_enabled=True)
        stop_event = Event()
        original_sleep = server_module.sleep

        def stop_after_first_iteration(_seconds):
            stop_event.set()

        server_module.sleep = stop_after_first_iteration
        try:
            service._push_acquired_data_to_parameters(stop_event)
        finally:
            server_module.sleep = original_sleep

        self.assertEqual(fake_acquisition.return_latest_state_calls, 1)
        self.assertEqual(fake_acquisition.return_data_calls, 1)
        self.assertEqual(service.parameters.acquisition_raw_data.value, raw_payload)
        self.assertIsNone(service.parameters.to_plot.value)
        published_state = pickle.loads(
            service.parameters.acquisition_scalar_state.value
        )
        self.assertEqual(published_state["error_signal"], 12)


if __name__ == "__main__":
    unittest.main()
