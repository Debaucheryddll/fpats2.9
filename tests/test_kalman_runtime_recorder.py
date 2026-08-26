import csv
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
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

import linien_server.tracking.kalman_runtime_recorder as recorder_module
from linien_server.tracking.kalman_runtime_recorder import (
    KALMAN_RUNTIME_RECORD_FIELDS,
    KalmanRuntimeCSVRecorder,
)


class KalmanRuntimeCSVRecorderTest(unittest.TestCase):
    def test_background_writer_persists_ordered_csv_and_final_status(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            recorder = KalmanRuntimeCSVRecorder(
                temporary_directory,
                flush_interval_s=0.01,
            )

            rows = [
                {
                    "timestamp_utc": "2026-08-26T01:02:03.000001Z",
                    "error_e": 0.25,
                    "amplitude_ab_counts": 1458.0,
                    "kalman_input_dt_fs": 42.0,
                    "kalman_estimated_dt_fs": 41.5,
                    "kalman_uncertainty_fs": 1.2,
                    "measurement_mode": "normal",
                    "observation_valid": True,
                    "observation_reason": "valid",
                },
                {
                    "timestamp_utc": "2026-08-26T01:02:03.001001Z",
                    "error_e": 0.75,
                    "amplitude_ab_counts": 100.0,
                    "kalman_input_dt_fs": float("nan"),
                    "kalman_estimated_dt_fs": 41.6,
                    "kalman_uncertainty_fs": 1.3,
                    "measurement_mode": "fade",
                    "observation_valid": False,
                    "observation_reason": "hard_low_amplitude",
                },
            ]
            with patch.object(
                recorder_module,
                "monotonic_ns",
                side_effect=[1_000_000_000, 1_250_000_000, 1_500_000_000],
            ):
                start_status = recorder.start()
                self.assertTrue(start_status["active"])
                self.assertIsNone(start_status["last_error"])

                for row in rows:
                    self.assertTrue(recorder.record(row))

            final_status = recorder.stop()
            self.assertFalse(final_status["active"])
            self.assertEqual(final_status["enqueued_rows"], 2)
            self.assertEqual(final_status["written_rows"], 2)
            self.assertEqual(final_status["dropped_rows"], 0)
            self.assertEqual(final_status["queued_rows"], 0)
            self.assertIsNone(final_status["last_error"])

            output_path = Path(final_status["path"])
            self.assertTrue(output_path.is_file())
            with output_path.open(encoding="utf-8", newline="") as output:
                reader = csv.DictReader(output)
                self.assertEqual(tuple(reader.fieldnames), KALMAN_RUNTIME_RECORD_FIELDS)
                persisted_rows = list(reader)

            self.assertEqual(len(persisted_rows), 2)
            self.assertEqual(persisted_rows[0]["elapsed_s"], "0.25")
            self.assertEqual(persisted_rows[1]["elapsed_s"], "0.5")
            self.assertEqual(persisted_rows[0]["sample_index"], "0")
            self.assertEqual(persisted_rows[1]["sample_index"], "1")
            self.assertEqual(persisted_rows[0]["error_e"], "0.25")
            self.assertEqual(persisted_rows[0]["measurement_mode"], "normal")
            self.assertEqual(persisted_rows[0]["observation_valid"], "True")
            self.assertEqual(
                persisted_rows[1]["observation_reason"],
                "hard_low_amplitude",
            )


if __name__ == "__main__":
    unittest.main()
