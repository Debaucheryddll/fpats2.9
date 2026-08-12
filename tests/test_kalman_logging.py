import logging
import sys
import types
import unittest
from pathlib import Path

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
from linien_server.tracking.tpfc_tracker import TPFCTrackerService
from linien_server.tracking.fixed_point_utils import FixedPointConverter


class NoDebugLogger:
    def isEnabledFor(self, level):
        return level < logging.DEBUG

    def debug(self, *_args, **_kwargs):
        raise AssertionError("per-cycle Kalman debug logging should be guarded")

    def info(self, *_args, **_kwargs):
        pass

    def warning(self, *_args, **_kwargs):
        pass

    def error(self, *_args, **_kwargs):
        pass

    def exception(self, *_args, **_kwargs):
        pass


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


class KalmanLoggingTest(unittest.TestCase):
    def test_cordic_amplitude_conversion_round_trips_server_scale(self):
        amplitude = 2.5
        raw = FixedPointConverter.amplitude_to_cordic_magnitude(
            amplitude, width=25, fractional_bits=10
        )
        restored = FixedPointConverter.cordic_magnitude_to_amplitude(
            raw, width=25, fractional_bits=10
        )

        self.assertAlmostEqual(restored, amplitude, delta=0.003)

    def test_kalman_module_overrides_parent_debug_default(self):
        self.assertEqual(kalman_filter.logger.level, logging.INFO)
        self.assertEqual(tpfc_tracker.logger.level, logging.INFO)

    def test_filter_skips_per_cycle_debug_when_debug_logging_is_disabled(self):
        kf = KalmanFilterTimeFrequency(**make_kalman_params())
        original_logger = kalman_filter.logger
        kalman_filter.logger = NoDebugLogger()
        try:
            kf.predict()
            kf.update(0.0, 4.0)
        finally:
            kalman_filter.logger = original_logger

    def test_tracker_skips_per_cycle_debug_when_debug_logging_is_disabled(self):
        tracker = TPFCTrackerService(
            device=FakeTrackerRegisters(),
            kalman_params=make_kalman_params(),
            loop_interval_s=0.01,
        )
        tracker._initialized_from_fpga = True

        original_filter_logger = kalman_filter.logger
        original_tracker_logger = tpfc_tracker.logger
        kalman_filter.logger = NoDebugLogger()
        tpfc_tracker.logger = NoDebugLogger()
        try:
            tracker.process_tracking_step()
        finally:
            kalman_filter.logger = original_filter_logger
            tpfc_tracker.logger = original_tracker_logger

        self.assertEqual(len(tracker.registers.targets), 1)


if __name__ == "__main__":
    unittest.main()
