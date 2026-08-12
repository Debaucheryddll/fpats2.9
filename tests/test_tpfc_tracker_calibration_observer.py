import sys
import types
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np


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

from linien_server.tracking.fixed_point_utils import FixedPointConverter
from linien_server.tracking.timing_calibration import (
    TimingCalibrationResult,
)
from linien_server.tracking.tpfc_tracker import TPFCTrackerService


FP_WIDTH = 25
FP_FRAC_BITS = 10


class FakeTrackerRegisters:
    def __init__(self, normalized_error=0.25, amplitude=4.0):
        self.raw_error = FixedPointConverter.float_to_fixed(
            normalized_error,
            FP_WIDTH,
            FP_FRAC_BITS,
        )
        self.raw_amplitude = (
            FixedPointConverter.amplitude_to_cordic_magnitude(
                amplitude,
                FP_WIDTH,
                FP_FRAC_BITS,
            )
        )
        self.targets = []

    def read_error_signal(self):
        return self.raw_error

    def read_amplitude_signal(self):
        return self.raw_amplitude

    def write_kalman_targets(self, *targets):
        self.targets.append(targets)


class SpyTimingCalibration:
    def __init__(self, valid=True):
        self.profile = SimpleNamespace(
            calibration_id="spy_calibration",
            time_limit_fs=110.0,
        )
        self.min_error = -0.8
        self.max_error = 0.8
        self.valid = valid
        self.seen_errors = []

    def calibrate(self, normalized_error):
        self.seen_errors.append(normalized_error)
        if not self.valid:
            return TimingCalibrationResult(
                time_offset_fs=float("nan"),
                valid=False,
                reason="out_of_range",
            )
        return TimingCalibrationResult(
            time_offset_fs=42.0,
            valid=True,
            reason="valid",
        )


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


class TPFCTrackerCalibrationObserverTest(unittest.TestCase):
    def test_observer_does_not_replace_normalized_kalman_input(self):
        registers = FakeTrackerRegisters(
            normalized_error=0.25,
            amplitude=4.0,
        )
        calibration = SpyTimingCalibration(valid=True)
        tracker = TPFCTrackerService(
            device=registers,
            kalman_params=make_kalman_params(),
            loop_interval_s=0.01,
            timing_calibration=calibration,
        )
        tracker._initialized_from_fpga = True

        with patch.object(
            tracker.kf,
            "update",
            wraps=tracker.kf.update,
        ) as update:
            tracker.process_tracking_step()

        normalized_error = calibration.seen_errors[0]
        self.assertAlmostEqual(normalized_error, 0.25, delta=0.001)
        self.assertAlmostEqual(
            update.call_args.args[0],
            normalized_error,
            places=12,
        )
        self.assertNotEqual(update.call_args.args[0], 42.0)
        self.assertEqual(len(registers.targets), 1)

        snapshot = tracker.get_latest_calibration_snapshot()
        self.assertTrue(snapshot.valid)
        self.assertEqual(snapshot.time_offset_fs, 42.0)
        self.assertEqual(snapshot.reason, "valid")
        self.assertEqual(snapshot.calibration_id, "spy_calibration")

    def test_out_of_range_observation_skips_update_but_keeps_prediction_path(self):
        registers = FakeTrackerRegisters(
            normalized_error=0.9,
            amplitude=4.0,
        )
        calibration = SpyTimingCalibration(valid=False)
        tracker = TPFCTrackerService(
            device=registers,
            kalman_params=make_kalman_params(),
            timing_calibration=calibration,
        )
        tracker._initialized_from_fpga = True

        with patch.object(
            tracker.kf,
            "update",
            wraps=tracker.kf.update,
        ) as update:
            tracker.process_tracking_step()

        update.assert_not_called()
        self.assertEqual(len(registers.targets), 1)
        diagnostics = tracker.get_calibration_diagnostics()
        self.assertEqual(diagnostics.total_samples, 1)
        self.assertEqual(diagnostics.valid_samples, 0)
        self.assertEqual(diagnostics.out_of_range_samples, 1)
        self.assertEqual(diagnostics.low_amplitude_samples, 0)
        self.assertEqual(diagnostics.non_finite_samples, 0)
        self.assertEqual(diagnostics.valid_fraction, 0.0)
        self.assertFalse(diagnostics.latest.valid)

    def test_physical_error_range_violation_skips_kalman_update(self):
        registers = FakeTrackerRegisters(
            normalized_error=64.0,
            amplitude=4.0,
        )
        tracker = TPFCTrackerService(
            device=registers,
            kalman_params=make_kalman_params(),
        )
        tracker._initialized_from_fpga = True

        with patch.object(
            tracker.kf,
            "update",
            wraps=tracker.kf.update,
        ) as update:
            tracker.process_tracking_step()

        update.assert_not_called()
        self.assertEqual(len(registers.targets), 1)
        snapshot = tracker.get_latest_calibration_snapshot()
        self.assertFalse(snapshot.valid)

    def test_hard_low_amplitude_skips_update_and_enters_fade_mode(self):
        registers = FakeTrackerRegisters(
            normalized_error=0.25,
            amplitude=0.25,
        )
        tracker = TPFCTrackerService(
            device=registers,
            kalman_params=make_kalman_params(),
        )
        tracker._initialized_from_fpga = True

        with patch.object(
            tracker.kf,
            "update",
            wraps=tracker.kf.update,
        ) as update:
            tracker.process_tracking_step()

        update.assert_not_called()
        self.assertEqual(len(registers.targets), 1)
        self.assertEqual(tracker.kf.measurement_mode, "fade")

    def test_hard_low_amplitude_uses_fade_hold_prediction(self):
        registers = FakeTrackerRegisters(
            normalized_error=0.25,
            amplitude=0.25,
        )
        tracker = TPFCTrackerService(
            device=registers,
            kalman_params=make_kalman_params(),
        )
        tracker._initialized_from_fpga = True
        tracker.kf.x[:, 0] = [0.0, 10.0, 1000.0]

        with (
            patch.object(tracker.kf, "predict", wraps=tracker.kf.predict) as predict,
            patch.object(
                tracker.kf,
                "predict_fade_hold",
                wraps=tracker.kf.predict_fade_hold,
            ) as fade_hold,
            patch.object(tracker.kf, "update", wraps=tracker.kf.update) as update,
        ):
            tracker.process_tracking_step()

        predict.assert_not_called()
        fade_hold.assert_called_once()
        update.assert_not_called()
        self.assertAlmostEqual(tracker.kf.x[0, 0], 0.005, places=12)
        self.assertAlmostEqual(tracker.kf.x[1, 0], 9.5, places=12)
        self.assertAlmostEqual(tracker.kf.x[2, 0], 800.0, places=12)

    def test_long_hard_low_amplitude_freezes_velocity_and_drift(self):
        registers = FakeTrackerRegisters(
            normalized_error=0.25,
            amplitude=0.25,
        )
        tracker = TPFCTrackerService(
            device=registers,
            kalman_params=make_kalman_params(),
        )
        tracker._initialized_from_fpga = True
        tracker._fade_hold_freeze_cycles = 1
        tracker.kf.x[:, 0] = [0.0, 10.0, 1000.0]

        tracker.process_tracking_step()
        x_after_first_hold = float(tracker.kf.x[0, 0])
        tracker.process_tracking_step()

        self.assertAlmostEqual(tracker.kf.x[0, 0], x_after_first_hold, places=12)
        self.assertEqual(tracker.kf.x[1, 0], 0.0)
        self.assertEqual(tracker.kf.x[2, 0], 0.0)

    def test_fade_band_uses_large_r_update_instead_of_dropping_sample(self):
        registers = FakeTrackerRegisters(
            normalized_error=0.25,
            amplitude=0.75,
        )
        tracker = TPFCTrackerService(
            device=registers,
            kalman_params=make_kalman_params(),
        )
        tracker._initialized_from_fpga = True

        with patch.object(
            tracker.kf,
            "update",
            wraps=tracker.kf.update,
        ) as update:
            tracker.process_tracking_step()

        update.assert_called_once()
        self.assertEqual(tracker.kf.measurement_mode, "fade")
        self.assertEqual(
            tracker.kf.last_measurement_variance,
            float(tracker.kf.R_fade[0, 0]),
        )
        self.assertEqual(len(registers.targets), 1)

    def test_low_amplitude_invalidates_calibration_before_conversion(self):
        calibration = SpyTimingCalibration(valid=True)
        tracker = TPFCTrackerService(
            device=FakeTrackerRegisters(),
            kalman_params=make_kalman_params(),
            timing_calibration=calibration,
        )

        snapshot = tracker._observe_timing_calibration(
            normalized_error=0.0,
            received_amplitude=0.999,
        )
        diagnostics = tracker.get_calibration_diagnostics()

        self.assertFalse(snapshot.valid)
        self.assertEqual(snapshot.reason, "low_amplitude")
        self.assertTrue(np.isnan(snapshot.time_offset_fs))
        self.assertEqual(calibration.seen_errors, [])
        self.assertEqual(diagnostics.total_samples, 1)
        self.assertEqual(diagnostics.valid_samples, 0)
        self.assertEqual(diagnostics.out_of_range_samples, 0)
        self.assertEqual(diagnostics.low_amplitude_samples, 1)
        self.assertEqual(diagnostics.non_finite_samples, 0)

    def test_amplitude_equal_to_threshold_remains_valid(self):
        calibration = SpyTimingCalibration(valid=True)
        tracker = TPFCTrackerService(
            device=FakeTrackerRegisters(),
            kalman_params=make_kalman_params(),
            timing_calibration=calibration,
        )

        snapshot = tracker._observe_timing_calibration(
            normalized_error=0.25,
            received_amplitude=tracker.kf.power_threshold,
        )
        diagnostics = tracker.get_calibration_diagnostics()

        self.assertTrue(snapshot.valid)
        self.assertEqual(snapshot.reason, "valid")
        self.assertEqual(calibration.seen_errors, [0.25])
        self.assertEqual(diagnostics.valid_samples, 1)
        self.assertEqual(diagnostics.low_amplitude_samples, 0)

    def test_default_profile_preserves_expected_sign(self):
        tracker = TPFCTrackerService(
            device=FakeTrackerRegisters(),
            kalman_params=make_kalman_params(),
        )

        positive_error = tracker._observe_timing_calibration(0.5, 4.0)
        negative_error = tracker._observe_timing_calibration(-0.5, 4.0)

        self.assertTrue(positive_error.valid)
        self.assertTrue(negative_error.valid)
        self.assertLess(positive_error.time_offset_fs, 0.0)
        self.assertGreater(negative_error.time_offset_fs, 0.0)

    def test_runtime_diagnostics_expose_kalman_timing_values(self):
        tracker = TPFCTrackerService(
            device=FakeTrackerRegisters(
                normalized_error=0.25,
                amplitude=4.0,
            ),
            kalman_params=make_kalman_params(),
        )

        tracker.process_tracking_step()
        diagnostics = tracker.get_kalman_runtime_diagnostics()

        self.assertIsNotNone(diagnostics)
        self.assertTrue(np.isfinite(diagnostics.input_time_offset_fs))
        self.assertTrue(np.isfinite(diagnostics.estimated_time_offset_fs))
        self.assertTrue(np.isfinite(diagnostics.time_uncertainty_fs))
        self.assertGreaterEqual(diagnostics.time_uncertainty_fs, 0.0)

    def test_non_finite_amplitude_is_counted_and_snapshot_is_immutable(self):
        tracker = TPFCTrackerService(
            device=FakeTrackerRegisters(),
            kalman_params=make_kalman_params(),
        )

        snapshot = tracker._observe_timing_calibration(
            normalized_error=0.0,
            received_amplitude=float("nan"),
        )
        diagnostics = tracker.get_calibration_diagnostics()

        self.assertFalse(snapshot.valid)
        self.assertEqual(snapshot.reason, "non_finite_amplitude")
        self.assertEqual(diagnostics.low_amplitude_samples, 0)
        self.assertEqual(diagnostics.non_finite_samples, 1)
        with self.assertRaises(FrozenInstanceError):
            snapshot.valid = True


if __name__ == "__main__":
    unittest.main()
