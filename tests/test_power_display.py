import sys
import types
import unittest
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(PROJECT_ROOT / "linien-common"))
sys.path.append(str(PROJECT_ROOT / "linien-gui"))

fake_importlib_metadata = types.ModuleType("importlib_metadata")
fake_importlib_metadata.version = lambda _name: "0.0.test"
sys.modules.setdefault("importlib_metadata", fake_importlib_metadata)

fake_appdirs = types.ModuleType("appdirs")


class FakeAppDirs:
    def __init__(self, _app_name):
        self.user_data_dir = str(PROJECT_ROOT / ".tmp_test_appdirs")


fake_appdirs.AppDirs = FakeAppDirs
sys.modules.setdefault("appdirs", fake_appdirs)

from linien_gui.power_display import (
    POWER_DISPLAY_SCALE_A,
    POWER_DISPLAY_SCALE_B,
    POWER_PLOT_SCALE,
    scale_power_for_curve,
    scale_power_for_display,
)


class PowerDisplayTest(unittest.TestCase):
    def test_displayed_power_uses_unity_channel_scales(self):
        self.assertEqual(POWER_DISPLAY_SCALE_A, 1)
        self.assertEqual(POWER_DISPLAY_SCALE_B, 1)
        self.assertEqual(scale_power_for_display(2.0, "a"), 2.0)
        self.assertEqual(scale_power_for_display(2.0, "b"), 2.0)

    def test_power_curves_use_configured_channel_and_plot_scales(self):
        self.assertEqual(
            scale_power_for_curve(2.0, "a"),
            2.0 * POWER_DISPLAY_SCALE_A * POWER_PLOT_SCALE,
        )
        self.assertEqual(
            scale_power_for_curve(2.0, "b"),
            2.0 * POWER_DISPLAY_SCALE_B * POWER_PLOT_SCALE,
        )

    def test_power_curve_scaling_accepts_numpy_series(self):
        power_series = np.array([1.0, 2.0, 3.0])

        np.testing.assert_allclose(
            scale_power_for_curve(power_series, "b"),
            power_series * POWER_DISPLAY_SCALE_B * POWER_PLOT_SCALE,
        )


if __name__ == "__main__":
    unittest.main()
