from datetime import datetime
from pathlib import Path
import sys
import types

import numpy as np
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = PROJECT_ROOT / "linien-gui" / "linien_gui" / "app.py"
RIGHT_PANEL_SOURCE = (
    PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "right_panel.py"
)
MAIN_WINDOW_UI = (
    PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "main_window.ui"
)

fake_importlib_metadata = types.ModuleType("importlib_metadata")
fake_importlib_metadata.version = lambda _name: "0.0.test"
sys.modules.setdefault("importlib_metadata", fake_importlib_metadata)

fake_appdirs = types.ModuleType("appdirs")


class FakeAppDirs:
    def __init__(self, _app_name):
        self.user_data_dir = str(PROJECT_ROOT / ".tmp_test_appdirs")


fake_appdirs.AppDirs = FakeAppDirs
sys.modules.setdefault("appdirs", fake_appdirs)

from linien_gui.scope_frame_export import (
    CONTIGUOUS_CAPTURE_POINTS,
    SCOPE_FRAME_EXPORT_COUNT,
    export_contiguous_scope_capture,
    export_scope_frames,
)


def test_export_contiguous_scope_capture_writes_one_81920_row_csv(tmp_path):
    indices = np.arange(CONTIGUOUS_CAPTURE_POINTS)
    frame = {
        "amplitude_signal_a": indices.astype(float),
        "amplitude_signal_b": (indices + 1).astype(float),
        "error_signal": ((indices % 200) - 100).astype(np.int16),
        "auxiliary_signal": ((indices % 40) - 20).astype(np.int16),
        "frame_metadata": {
            "frame_type": "contiguous_capture",
            "point_count": CONTIGUOUS_CAPTURE_POINTS,
            "decimation": 8,
            "sample_interval_s": 64e-9,
            "capture_duration_s": 0.00524288,
            "error_fractional_bits": 10,
            "continuity_verified": True,
            "samples_accepted": CONTIGUOUS_CAPTURE_POINTS,
            "samples_written": CONTIGUOUS_CAPTURE_POINTS,
            "fifo_overflow": False,
            "axi_error": False,
        },
    }

    path = export_contiguous_scope_capture(
        frame,
        tmp_path,
        timestamp=datetime(2026, 8, 25, 1, 2, 3, 456789),
    )

    values = np.loadtxt(path, delimiter=",", comments="#")
    assert values.shape == (CONTIGUOUS_CAPTURE_POINTS, 9)
    assert values[0, 1] == 0
    assert values[-1, 1] == pytest.approx(
        (CONTIGUOUS_CAPTURE_POINTS - 1) * 64e-9
    )
    text_prefix = path.read_text(encoding="utf-8")[:2000]
    assert "# continuity_verified: True" in text_prefix
    assert "# samples_written: 81920" in text_prefix


def make_frame(sequence: int) -> dict:
    return {
        "time_s": np.array([0.0, 8e-9, 16e-9]),
        "amplitude_signal_a": np.array([0.0, 2048.0, 4096.0]) + sequence,
        "amplitude_signal_b": np.array([4.0, 4.0, 4.0]),
        "error_signal": np.array([-1.0, 1 / 1024, 1.0]),
        "frame_metadata": {
            "sequence": sequence,
            "timestamp_utc": f"2026-08-19T00:00:0{sequence}+00:00",
            "point_count": 3,
            "decimation": 1,
            "sample_interval_s": 8e-9,
            "error_fractional_bits": 10,
        },
    }


def test_export_scope_frames_writes_five_chronological_numbered_csv_files(tmp_path):
    frames = [make_frame(sequence) for sequence in range(1, 6)]

    paths = export_scope_frames(
        frames,
        tmp_path,
        timestamp=datetime(2026, 8, 19, 12, 34, 56, 123456),
    )

    assert len(paths) == SCOPE_FRAME_EXPORT_COUNT
    assert [path.name[-5:] for path in paths] == [
        "1.csv",
        "2.csv",
        "3.csv",
        "4.csv",
        "5.csv",
    ]
    assert all(path.exists() for path in paths)
    first_text = paths[0].read_text(encoding="utf-8")
    last_text = paths[-1].read_text(encoding="utf-8")
    assert "# sequence: 1" in first_text
    assert "# sequence: 5" in last_text
    assert "amplitude_a_counts" in first_text
    assert "amplitude_a_vpp" in first_text
    assert "error_signal,error_signal_q10" in first_text
    first_values = np.loadtxt(paths[0], delimiter=",", comments="#")
    assert first_values.shape == (3, 8)
    assert first_values[:, 7].tolist() == [-1024.0, 1.0, 1024.0]


def test_export_scope_frames_requires_exactly_five_frames(tmp_path):
    with pytest.raises(ValueError, match="Exactly 5"):
        export_scope_frames([make_frame(1)], tmp_path)


def test_gui_checkbox_is_a_five_frame_export_action_not_a_50_hz_recorder():
    ui_text = MAIN_WINDOW_UI.read_text(encoding="utf-8")
    right_panel_source = RIGHT_PANEL_SOURCE.read_text(encoding="utf-8")
    app_source = APP_SOURCE.read_text(encoding="utf-8")

    assert "Save latest 5 Scope frames" in ui_text
    assert "Record Power A/B samples (50 Hz)" not in ui_text
    assert "export_scope_frames(" in right_panel_source
    assert "exposed_start_power_ab_recording" not in right_panel_source
    assert "exposed_stop_power_ab_recording" not in right_panel_source
    assert "recorded_plot_data" not in app_source
    assert "save_recorded_plot_data" not in app_source
