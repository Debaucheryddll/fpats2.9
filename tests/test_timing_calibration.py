import csv
import json
import sys
import tempfile
import types
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SERVER_SRC = PROJECT_ROOT / "linien-server"
COMMON_SRC = PROJECT_ROOT / "linien-common"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(SERVER_SRC) not in sys.path:
    sys.path.insert(0, str(SERVER_SRC))
if str(COMMON_SRC) not in sys.path:
    sys.path.insert(0, str(COMMON_SRC))

fake_importlib_metadata = types.ModuleType("importlib_metadata")
fake_importlib_metadata.version = lambda _name: "0.0.test"
sys.modules.setdefault("importlib_metadata", fake_importlib_metadata)

fake_appdirs = types.ModuleType("appdirs")


class FakeAppDirs:
    def __init__(self, _app_name):
        self.user_data_dir = str(PROJECT_ROOT / ".tmp_test_appdirs")


fake_appdirs.AppDirs = FakeAppDirs
sys.modules.setdefault("appdirs", fake_appdirs)

from linien_server.tracking.timing_calibration import (
    PMF_20260703_V1,
    SCOPE_20260826_LINEAR_V1,
    TimingCalibration,
)
from scripts.replay_timing_calibration import (
    acceptance_passed,
    central_zero_crossing,
    replay,
)


class TimingCalibrationTest(unittest.TestCase):
    def setUp(self):
        self.calibration = TimingCalibration()

    def test_profile_has_expected_zero_slope_and_error_range(self):
        self.assertEqual(
            self.calibration.profile.calibration_id,
            "scope_20260826_linear_v1",
        )
        self.assertAlmostEqual(
            self.calibration.zero_slope_per_ps,
            1.5069,
            places=12,
        )
        self.assertAlmostEqual(
            self.calibration.max_error,
            1.0,
            places=12,
        )
        self.assertAlmostEqual(
            self.calibration.min_error,
            -1.0,
            places=12,
        )

    def test_forward_curve_is_strictly_increasing_and_zero_centered(self):
        limit_fs = self.calibration.profile.time_limit_fs
        time_fs = np.linspace(-limit_fs, limit_fs, 2_201)
        error = self.calibration.time_to_error(time_fs)

        self.assertTrue(np.all(np.diff(error) > 0))
        self.assertEqual(self.calibration.time_to_error(0.0), 0.0)
        self.assertLess(self.calibration.time_to_error(-50.0), 0.0)
        self.assertGreater(self.calibration.time_to_error(50.0), 0.0)
        self.assertAlmostEqual(
            self.calibration.time_to_error(-limit_fs),
            -1.0,
            places=12,
        )
        self.assertAlmostEqual(
            self.calibration.time_to_error(limit_fs),
            1.0,
            places=12,
        )

    def test_lookup_round_trip_is_sub_millifemtosecond(self):
        limit_fs = self.calibration.profile.time_limit_fs
        reference_fs = np.linspace(-limit_fs, limit_fs, 4_401)
        error = self.calibration.time_to_error(reference_fs)
        estimate_fs, valid = self.calibration.calibrate_many(error)

        self.assertTrue(np.all(valid))
        self.assertLess(
            float(np.max(np.abs(estimate_fs - reference_fs))),
            0.001,
        )

    def test_scalar_calibration_marks_invalid_values_without_clipping(self):
        zero = self.calibration.calibrate(0.0)
        self.assertTrue(zero.valid)
        self.assertAlmostEqual(zero.time_offset_fs, 0.0, places=12)
        self.assertEqual(zero.reason, "valid")

        for value, reason in (
            (self.calibration.max_error + 0.01, "out_of_range"),
            (self.calibration.min_error - 0.01, "out_of_range"),
            (float("nan"), "non_finite"),
        ):
            result = self.calibration.calibrate(value)
            self.assertFalse(result.valid)
            self.assertTrue(np.isnan(result.time_offset_fs))
            self.assertEqual(result.reason, reason)

    def test_non_monotonic_profile_is_rejected(self):
        invalid_profile = replace(
            SCOPE_20260826_LINEAR_V1,
            coefficients_u1_to_un=(1.0, 0.0, -1.0),
        )
        with self.assertRaisesRegex(ValueError, "strictly monotonic"):
            TimingCalibration(profile=invalid_profile)

    def test_legacy_negative_slope_profile_remains_supported(self):
        calibration = TimingCalibration(profile=PMF_20260703_V1)
        self.assertLess(calibration.zero_slope_per_ps, 0.0)
        self.assertGreater(calibration.time_to_error(-50.0), 0.0)
        self.assertLess(calibration.time_to_error(50.0), 0.0)


class TimingCalibrationReplayTest(unittest.TestCase):
    def test_central_zero_crossing_uses_nearest_crossing(self):
        delay_ps = np.asarray([-2.0, -1.0, 0.0, 1.0, 2.0])
        error = np.asarray([1.0, -1.0, 1.0, -1.0, 1.0])

        self.assertAlmostEqual(
            central_zero_crossing(delay_ps, error),
            -0.5,
        )

    def test_synthetic_replay_writes_passing_report(self):
        calibration = TimingCalibration()
        reference_fs = np.linspace(-110.0, 110.0, 441)
        error = calibration.time_to_error(reference_fs)

        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_path = Path(temporary_directory)
            input_path = temporary_path / "synthetic_error_curve.csv"
            output_dir = temporary_path / "replay"
            with input_path.open(
                "w",
                encoding="utf-8",
                newline="",
            ) as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=(
                        "relative_delay_ps",
                        "error_smoothed",
                        "error_raw",
                    ),
                )
                writer.writeheader()
                for time_fs, error_value in zip(reference_fs, error):
                    writer.writerow(
                        {
                            "relative_delay_ps": time_fs / 1_000.0,
                            "error_smoothed": error_value,
                            "error_raw": error_value,
                        }
                    )

            replay_csv, report_json, report = replay(
                input_path,
                output_dir,
            )

            self.assertTrue(replay_csv.exists())
            self.assertTrue(report_json.exists())
            self.assertTrue(report["acceptance_passed"])
            self.assertTrue(
                acceptance_passed(report["smoothed_metrics"])
            )
            self.assertLess(
                report["smoothed_metrics"]["max_abs_fs"],
                0.001,
            )

            saved_report = json.loads(
                report_json.read_text(encoding="utf-8")
            )
            self.assertEqual(
                saved_report["profile"]["calibration_id"],
                "scope_20260826_linear_v1",
            )
            self.assertTrue(saved_report["acceptance_passed"])


if __name__ == "__main__":
    unittest.main()
