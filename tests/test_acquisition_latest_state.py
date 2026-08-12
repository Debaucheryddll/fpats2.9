import sys
import types
import unittest
import csv
import io
import pickle
from pathlib import Path
from threading import Event, Lock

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

fake_rpyc = types.ModuleType("rpyc")
fake_rpyc.Service = object
fake_utils_server = types.ModuleType("rpyc.utils.server")
fake_utils_server.ThreadedServer = object
sys.modules.setdefault("rpyc", fake_rpyc)
sys.modules.setdefault("rpyc.utils.server", fake_utils_server)

fake_iir_coeffs = types.ModuleType("linien_server.iir_coeffs")
fake_iir_coeffs.get_params = lambda b, _a, _shift, _width: (b, [], {})
sys.modules.setdefault("linien_server.iir_coeffs", fake_iir_coeffs)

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

import linien_server.acquisition as acquisition_module
from linien_server.acquisition import (
    AMPLITUDE_AB_RECORD_FIELDS,
    AMPLITUDE_AB_RECORD_INTERVAL_S,
    AMPLITUDE_AB_RECORD_RATE_HZ,
    AcquisitionService,
)


def make_service_with_latest_state():
    service = object.__new__(AcquisitionService)
    service.latest_state = None
    service.latest_state_version = 0
    service.latest_state_uuid = None
    service.latest_state_lock = Lock()
    service.power_ab_record_start_monotonic = None
    service.data_uuid = 123.0
    service.pause_event = Event()
    return service


class FakeJoinableThread:
    def __init__(self):
        self.join_called = False

    def join(self):
        self.join_called = True


class FakeRecordThread:
    instances = []

    def __init__(self, target, args, daemon):
        self.target = target
        self.args = args
        self.daemon = daemon
        self.start_called = False
        self.join_called = False
        FakeRecordThread.instances.append(self)

    def start(self):
        self.start_called = True

    def join(self):
        self.join_called = True


class AcquisitionLatestStateTest(unittest.TestCase):
    def test_return_latest_state_reports_no_data_initially(self):
        service = make_service_with_latest_state()

        changed, version, state, uuid = service.exposed_return_latest_state(0)

        self.assertFalse(changed)
        self.assertEqual(version, 0)
        self.assertIsNone(state)
        self.assertIsNone(uuid)

    def test_update_latest_state_increments_version_and_returns_state(self):
        service = make_service_with_latest_state()
        state = {"error_signal": 12, "amplitude_signal": 3.5}

        service._update_latest_state(state)

        changed, version, returned_state, uuid = service.exposed_return_latest_state(0)
        self.assertTrue(changed)
        self.assertEqual(version, 1)
        self.assertIs(returned_state, state)
        self.assertEqual(uuid, 123.0)

    def test_return_latest_state_pickled_returns_bytes_for_changed_state(self):
        service = make_service_with_latest_state()
        state = {"error_signal": 12, "amplitude_signal": 3.5}
        service._update_latest_state(state)

        changed, version, payload, uuid = service.exposed_return_latest_state_pickled(
            0
        )

        self.assertTrue(changed)
        self.assertEqual(version, 1)
        self.assertEqual(pickle.loads(payload), state)
        self.assertEqual(uuid, 123.0)

    def test_return_latest_state_pickled_suppresses_unchanged_version(self):
        service = make_service_with_latest_state()
        service._update_latest_state({"error_signal": 12})

        changed, version, payload, uuid = service.exposed_return_latest_state_pickled(
            1
        )

        self.assertFalse(changed)
        self.assertEqual(version, 1)
        self.assertIsNone(payload)
        self.assertEqual(uuid, 123.0)

    def test_read_data_uses_amplitude_csrs_and_restores_cordic_scale(self):
        service = object.__new__(AcquisitionService)
        service.slow_data_dirty = False
        service.slow_data_cache = {"cached_slow_value": 1}
        requested_keys = []
        raw_values = {
            "err_calc_out_e": 0,
            "err_calc_power_signal_out": 1024,
            "err_calc_power_signal_a_out": 768,
            "err_calc_power_signal_b_out": 256,
            "err_calc_amplitude_signal_out": 1024,
            "err_calc_amplitude_signal_a_out": 768,
            "err_calc_amplitude_signal_b_out": 256,
            "scan_tracker_fsm_state": 2,
            "scan_tracker_power_level": 1024,
            "kalman_targets_power_threshold_target_cmd": 512,
        }

        def get_many(keys):
            requested_keys.extend(keys)
            return {key: raw_values[key] for key in keys}

        service._csr_get_many = get_many

        data = service.read_data()

        self.assertIn("err_calc_amplitude_signal_out", requested_keys)
        self.assertIn("err_calc_amplitude_signal_a_out", requested_keys)
        self.assertIn("err_calc_amplitude_signal_b_out", requested_keys)
        self.assertNotIn("err_calc_power_signal_out", requested_keys)
        self.assertNotIn("power_signal", data)
        self.assertAlmostEqual(data["amplitude_signal"], 4.0 / 1.646760258121)
        self.assertAlmostEqual(
            data["amplitude_signal_a"], 0.75 * 4.0 / 1.646760258121
        )
        self.assertAlmostEqual(
            data["amplitude_signal_b"], 0.25 * 4.0 / 1.646760258121
        )
        self.assertEqual(data["scan_tracker_state"], 2)
        self.assertAlmostEqual(
            data["scan_tracker_power_level"], 4.0 / 1.646760258121
        )
        self.assertAlmostEqual(
            data["amplitude_sum_threshold"], 2.0 / 1.646760258121
        )

    def test_return_latest_state_suppresses_unchanged_version(self):
        service = make_service_with_latest_state()
        service._update_latest_state({"error_signal": 12})

        changed, version, state, uuid = service.exposed_return_latest_state(1)

        self.assertFalse(changed)
        self.assertEqual(version, 1)
        self.assertIsNone(state)
        self.assertEqual(uuid, 123.0)

    def test_clear_latest_state_removes_state_without_rewinding_version(self):
        service = make_service_with_latest_state()
        service._update_latest_state({"error_signal": 12})

        service._clear_latest_state()
        changed, version, state, uuid = service.exposed_return_latest_state(0)

        self.assertFalse(changed)
        self.assertEqual(version, 1)
        self.assertIsNone(state)
        self.assertIsNone(uuid)

    def test_amplitude_ab_record_interval_targets_twenty_hz(self):
        self.assertEqual(AMPLITUDE_AB_RECORD_RATE_HZ, 20.0)
        self.assertAlmostEqual(AMPLITUDE_AB_RECORD_INTERVAL_S, 1.0 / 20.0)

    def test_amplitude_ab_record_uses_first_valid_sample_as_time_zero(self):
        service = make_service_with_latest_state()
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=AMPLITUDE_AB_RECORD_FIELDS)
        writer.writeheader()

        service._update_latest_state(
            {"amplitude_signal_a": 2.0, "amplitude_signal_b": 0.5}
        )
        self.assertTrue(
            service._write_amplitude_ab_record_sample(
                writer,
                sample_monotonic=10.0,
                timestamp_utc="2026-06-24T00:00:00.000000",
            )
        )

        service._update_latest_state(
            {"amplitude_signal_a": 2.5, "amplitude_signal_b": 0.75}
        )
        self.assertTrue(
            service._write_amplitude_ab_record_sample(
                writer,
                sample_monotonic=10.025,
                timestamp_utc="2026-06-24T00:00:00.025000",
            )
        )

        rows = list(csv.DictReader(io.StringIO(output.getvalue())))
        self.assertEqual(rows[0]["elapsed_s"], "0.000000000")
        self.assertEqual(rows[0]["amplitude_signal_a"], "2.000000000")
        self.assertEqual(rows[0]["amplitude_signal_b"], "0.500000000")
        self.assertEqual(rows[1]["elapsed_s"], "0.025000000")
        self.assertEqual(rows[1]["amplitude_signal_a"], "2.500000000")
        self.assertEqual(rows[1]["amplitude_signal_b"], "0.750000000")

    def test_amplitude_ab_record_skips_until_both_values_are_available(self):
        service = make_service_with_latest_state()
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=AMPLITUDE_AB_RECORD_FIELDS)
        writer.writeheader()

        service._update_latest_state({"amplitude_signal_a": 2.0})

        self.assertFalse(
            service._write_amplitude_ab_record_sample(
                writer,
                sample_monotonic=10.0,
                timestamp_utc="2026-06-24T00:00:00.000000",
            )
        )
        self.assertIsNone(service.power_ab_record_start_monotonic)
        self.assertEqual(list(csv.DictReader(io.StringIO(output.getvalue()))), [])

    def test_start_amplitude_ab_recording_is_explicit(self):
        service = make_service_with_latest_state()
        service.power_ab_record_thread = None
        service.power_ab_record_stop_event = Event()
        service.power_ab_record_path = None
        original_thread = acquisition_module.Thread
        FakeRecordThread.instances = []
        acquisition_module.Thread = FakeRecordThread

        try:
            status = service.exposed_start_amplitude_ab_recording()
        finally:
            acquisition_module.Thread = original_thread

        self.assertTrue(status["running"])
        self.assertTrue(FakeRecordThread.instances[0].start_called)
        self.assertFalse(service.power_ab_record_stop_event.is_set())
        self.assertIsNone(service.power_ab_record_start_monotonic)
        self.assertEqual(status["path"], str(service.power_ab_record_path))

    def test_start_amplitude_ab_recording_is_idempotent(self):
        service = make_service_with_latest_state()
        service.power_ab_record_stop_event = Event()
        service.power_ab_record_path = Path("/tmp/existing.csv")
        service.power_ab_record_thread = FakeJoinableThread()

        status = service.exposed_start_amplitude_ab_recording()

        self.assertTrue(status["running"])
        self.assertEqual(status["path"], str(Path("/tmp/existing.csv")))

    def test_stop_amplitude_ab_recording_stops_recorder_when_requested(self):
        service = make_service_with_latest_state()
        service.power_ab_record_stop_event = Event()
        service.power_ab_record_path = Path("/tmp/power.csv")
        thread = FakeJoinableThread()
        service.power_ab_record_thread = thread

        status = service.exposed_stop_amplitude_ab_recording()

        self.assertFalse(status["running"])
        self.assertEqual(status["path"], str(Path("/tmp/power.csv")))
        self.assertTrue(service.power_ab_record_stop_event.is_set())
        self.assertTrue(thread.join_called)
        self.assertIsNone(service.power_ab_record_thread)

    def test_stop_acquisition_does_not_stop_power_ab_recorder(self):
        service = object.__new__(AcquisitionService)
        service.stop_event = Event()
        service.thread = FakeJoinableThread()
        service.power_ab_record_stop_event = Event()
        service.power_ab_record_thread = FakeJoinableThread()
        original_start_nginx = acquisition_module.start_nginx
        acquisition_module.start_nginx = lambda: None

        try:
            service.exposed_stop_acquisition()
        finally:
            acquisition_module.start_nginx = original_start_nginx

        self.assertTrue(service.stop_event.is_set())
        self.assertTrue(service.thread.join_called)
        self.assertFalse(service.power_ab_record_stop_event.is_set())
        self.assertFalse(service.power_ab_record_thread.join_called)


if __name__ == "__main__":
    unittest.main()
