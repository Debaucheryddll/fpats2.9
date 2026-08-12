import logging
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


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

from linien_server import kalman_filter
from linien_server.kalman_filter import KalmanFilterTimeFrequency
from linien_server.tracking import tpfc_tracker
from linien_server.tracking.logging_utils import RepeatedEventLogger
from linien_server.tracking.tpfc_tracker import TPFCTrackerService


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class RecordingLogger:
    def __init__(self, debug_enabled=True):
        self.debug_enabled = debug_enabled
        self.records = []

    def isEnabledFor(self, level):
        if level == logging.DEBUG:
            return self.debug_enabled
        return True

    def log(self, level, message, *args, **kwargs):
        if args:
            message = message % args
        self.records.append(
            (level, message, bool(kwargs.get("exc_info", False)))
        )

    def debug(self, message, *args, **kwargs):
        self.log(logging.DEBUG, message, *args, **kwargs)

    def info(self, message, *args, **kwargs):
        self.log(logging.INFO, message, *args, **kwargs)

    def warning(self, message, *args, **kwargs):
        self.log(logging.WARNING, message, *args, **kwargs)

    def error(self, message, *args, **kwargs):
        self.log(logging.ERROR, message, *args, **kwargs)

    def exception(self, message, *args, **kwargs):
        kwargs["exc_info"] = True
        self.log(logging.ERROR, message, *args, **kwargs)


class FakeTrackerRegisters:
    def __init__(self):
        self.targets = []

    def read_error_signal(self):
        return 0

    def read_amplitude_signal(self):
        return 4096

    def write_kalman_targets(self, *targets):
        self.targets.append(targets)


def make_kalman_params():
    return {
        "dt": 0.01,
        "process_noise_std_t": 0.003,
        "process_noise_std_f": 0.05,
        "process_noise_std_drift": 0.3,
        "base_measurement_noise_std": 1e-2,
        "fade_measurement_noise_std": 0.3,
        "power_threshold": 1.0,
        "initial_state": [0.0, 0.0, 0.0],
        "initial_covariance_diag": [0.0004, 0.04, 1.0],
    }


class RepeatedEventLoggerTest(unittest.TestCase):
    def test_first_repeat_summary_and_recovery_are_rate_limited(self):
        clock = FakeClock()
        logger = RecordingLogger()
        events = RepeatedEventLogger(logger, clock=clock)

        emitted = events.report(
            "read_failure",
            "read failed",
            level=logging.ERROR,
            interval_s=5.0,
            exc_info=True,
        )
        self.assertTrue(emitted)
        self.assertEqual(len(logger.records), 1)
        self.assertTrue(logger.records[0][2])

        clock.now = 1.0
        self.assertFalse(
            events.report(
                "read_failure",
                "read failed",
                level=logging.ERROR,
                interval_s=5.0,
                exc_info=True,
            )
        )
        self.assertEqual(len(logger.records), 1)

        clock.now = 5.0
        self.assertTrue(
            events.report(
                "read_failure",
                "read failed",
                level=logging.ERROR,
                interval_s=5.0,
                exc_info=True,
            )
        )
        self.assertEqual(len(logger.records), 2)
        self.assertIn("重复发生 2 次", logger.records[1][1])
        self.assertFalse(logger.records[1][2])

        self.assertTrue(
            events.recover("read_failure", "read recovered")
        )
        self.assertEqual(len(logger.records), 3)
        self.assertIn("共抑制 2 条", logger.records[2][1])
        self.assertFalse(
            events.recover("read_failure", "read recovered")
        )


class KalmanLoggingFrequencyTest(unittest.TestCase):
    def test_measurement_mode_logs_only_on_transition(self):
        logger = RecordingLogger(debug_enabled=True)
        with patch.object(kalman_filter, "logger", logger):
            kf = KalmanFilterTimeFrequency(**make_kalman_params())
            kf.update(0.0, 4.0)
            kf.update(0.0, 4.0)
            kf.update(0.0, 0.5)
            kf.update(0.0, 0.5)

        transitions = [
            message
            for level, message, _exc_info in logger.records
            if level == logging.INFO and "模式切换" in message
        ]
        debug_records = [
            record
            for record in logger.records
            if record[0] == logging.DEBUG
        ]
        self.assertEqual(len(transitions), 2)
        self.assertIn("uninitialized -> normal", transitions[0])
        self.assertIn("normal -> fade", transitions[1])
        self.assertEqual(debug_records, [])

    def test_tracker_emits_time_based_combined_summaries(self):
        registers = FakeTrackerRegisters()
        tracker = TPFCTrackerService(
            device=registers,
            kalman_params=make_kalman_params(),
            loop_interval_s=0.01,
        )
        tracker._initialized_from_fpga = True
        tracker.process_tracking_step()
        self.assertEqual(len(registers.targets), 1)

        logger = RecordingLogger(debug_enabled=True)
        tracker._last_debug_summary_monotonic = 0.0
        tracker._last_health_summary_monotonic = 0.0
        tracker._cycles_since_health_summary = 500

        with (
            patch.object(tpfc_tracker, "logger", logger),
            patch.object(tpfc_tracker.time, "monotonic", return_value=5.0),
        ):
            tracker._maybe_log_summaries()
            tracker._maybe_log_summaries()

        debug_records = [
            record for record in logger.records if record[0] == logging.DEBUG
        ]
        info_records = [
            record for record in logger.records if record[0] == logging.INFO
        ]
        self.assertEqual(len(debug_records), 1)
        self.assertIn("TPFC周期摘要", debug_records[0][1])
        self.assertEqual(len(info_records), 1)
        self.assertIn("TPFC健康摘要", info_records[0][1])


if __name__ == "__main__":
    unittest.main()

