import csv
import sys
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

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

from linien_server.performance_stats import (
    DEFAULT_PERFORMANCE_FIELDS,
    PerformanceStatsLogger,
)


class PerformanceStatsLoggerTest(unittest.TestCase):
    def test_default_fields_include_latest_state_publisher_metrics(self):
        self.assertIn("return_latest_state_calls", DEFAULT_PERFORMANCE_FIELDS)
        self.assertIn("return_latest_state_new", DEFAULT_PERFORMANCE_FIELDS)
        self.assertIn("return_latest_state_seconds", DEFAULT_PERFORMANCE_FIELDS)

    def test_flush_writes_aggregated_csv_row(self):
        with TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "stats.csv"
            logger = PerformanceStatsLogger(
                component="server",
                output_path=output_path,
                flush_interval_s=1.0,
                now_fn=lambda: 10.0,
            )

            logger.count("return_data_calls")
            logger.duration("pickle_loads", 0.002)
            logger.count("to_plot_updates", 3)

            self.assertTrue(logger.flush_if_due(force=True))

            with output_path.open(newline="") as stats_file:
                rows = list(csv.DictReader(stats_file))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["component"], "server")
            self.assertEqual(rows[0]["return_data_calls"], "1")
            self.assertEqual(rows[0]["pickle_loads_calls"], "1")
            self.assertEqual(rows[0]["pickle_loads_seconds"], "0.002000000")
            self.assertEqual(rows[0]["to_plot_updates"], "3")

    def test_flush_waits_for_interval(self):
        now = [10.0]
        with TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "stats.csv"
            logger = PerformanceStatsLogger(
                component="acquisition",
                output_path=output_path,
                flush_interval_s=1.0,
                now_fn=lambda: now[0],
            )

            logger.count("read_data_calls")

            self.assertFalse(logger.flush_if_due())
            self.assertFalse(output_path.exists())

            now[0] = 11.0
            self.assertTrue(logger.flush_if_due())
            self.assertTrue(output_path.exists())

    def test_disabled_logger_does_not_write(self):
        with TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "stats.csv"
            logger = PerformanceStatsLogger(
                component="server",
                output_path=output_path,
                enabled=False,
            )

            logger.count("loop_iterations")
            logger.duration("read_data", 0.01)

            self.assertFalse(logger.flush_if_due(force=True))
            self.assertFalse(output_path.exists())


if __name__ == "__main__":
    unittest.main()
