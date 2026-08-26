import xml.etree.ElementTree as ET
import sys
import types
from pathlib import Path

import numpy as np
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]

fake_importlib_metadata = types.ModuleType("importlib_metadata")
fake_importlib_metadata.version = lambda _name: "0.0.test"
sys.modules.setdefault("importlib_metadata", fake_importlib_metadata)

fake_appdirs = types.ModuleType("appdirs")


class FakeAppDirs:
    def __init__(self, _app_name):
        self.user_data_dir = str(PROJECT_ROOT / ".tmp_test_appdirs")


fake_appdirs.AppDirs = FakeAppDirs
sys.modules.setdefault("appdirs", fake_appdirs)

from linien_common.common import (
    DECIMATION,
    DISPLAY_FRAME_POINTS,
    ERROR_SIGNAL_Q10_FRACTIONAL_BITS,
    SCOPE_CLOCK_HZ,
)
from linien_gui.scope_frame import prepare_scope_display_frame
from linien_gui.voltage_calibration import (
    adc_restored_series_to_calibrated_vpp,
)


PLOT_WIDGET = PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "plot_widget.py"
PSD_PLOT_WIDGET = (
    PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "psd_plot_widget.py"
)
VIEW_PANEL_UI = PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "view_panel.ui"


def make_display_frame():
    error = np.zeros(DISPLAY_FRAME_POINTS, dtype=np.int16)
    error[:6] = [-1024, -1, 0, 1, 341, 1024]
    return {
        "amplitude_signal_a": np.arange(DISPLAY_FRAME_POINTS, dtype=np.float64),
        "amplitude_signal_b": np.full(DISPLAY_FRAME_POINTS, 4096.0, dtype=np.float64),
        "error_signal": error,
        "auxiliary_signal": np.zeros(DISPLAY_FRAME_POINTS, dtype=np.int16),
        "frame_metadata": {
            "frame_type": "display",
            "sequence": 1,
            "point_count": DISPLAY_FRAME_POINTS,
            "decimation": DECIMATION,
            "sample_interval_s": DECIMATION / SCOPE_CLOCK_HZ,
            "trigger_source": "software_immediate",
            "timestamp_utc": "2026-08-18T00:00:00+00:00",
            "error_fractional_bits": ERROR_SIGNAL_Q10_FRACTIONAL_BITS,
            "amplitude_storage_shift": 11,
        },
    }


def test_display_frame_restores_q10_and_real_time_axis():
    prepared = prepare_scope_display_frame(make_display_frame())

    assert len(prepared["time_s"]) == DISPLAY_FRAME_POINTS
    assert len(prepared["amplitude_signal_a"]) == DISPLAY_FRAME_POINTS
    assert len(prepared["amplitude_signal_b"]) == DISPLAY_FRAME_POINTS
    assert len(prepared["error_signal"]) == DISPLAY_FRAME_POINTS
    assert prepared["error_signal"][:6].tolist() == [
        -1.0,
        -1 / 1024,
        0.0,
        1 / 1024,
        341 / 1024,
        1.0,
    ]
    assert prepared["time_s"][0] == 0.0
    assert prepared["time_s"][-1] == pytest.approx(
        (DISPLAY_FRAME_POINTS - 1) * DECIMATION / SCOPE_CLOCK_HZ
    )


@pytest.mark.parametrize(
    ("mutation", "exception"),
    [
        (lambda frame: frame.update(error_signal=0), ValueError),
        (
            lambda frame: frame["frame_metadata"].update(point_count=2048),
            ValueError,
        ),
        (
            lambda frame: frame["frame_metadata"].update(error_fractional_bits=9),
            ValueError,
        ),
        (
            lambda frame: frame["frame_metadata"].update(
                sample_interval_s=1 / SCOPE_CLOCK_HZ
            ),
            ValueError,
        ),
        (
            lambda frame: frame.update(
                error_signal=np.zeros(DISPLAY_FRAME_POINTS, dtype=np.float64)
            ),
            TypeError,
        ),
    ],
)
def test_display_frame_rejects_incompatible_payloads(mutation, exception):
    frame = make_display_frame()
    mutation(frame)

    with pytest.raises(exception):
        prepare_scope_display_frame(frame)


def test_amplitude_frame_calibration_is_vectorized_and_channel_specific():
    counts = np.array([0.0, 2048.0, 4096.0])

    assert np.allclose(
        adc_restored_series_to_calibrated_vpp(counts, "A"),
        [0.0, 0.5, 1.0],
    )
    assert np.allclose(
        adc_restored_series_to_calibrated_vpp(counts, "B"),
        [0.0, 0.5, 1.0],
    )


def test_view_panel_exposes_exactly_three_scope_curve_switches():
    root = ET.parse(VIEW_PANEL_UI).getroot()
    expected = {
        "showAmplitudeACheckBox": "Show Amplitude A",
        "showAmplitudeBCheckBox": "Show Amplitude B",
        "showErrorSignalCheckBox": "Show Error Signal",
    }

    checkboxes = {
        widget.attrib["name"]: widget.findtext("./property[@name='text']/string")
        for widget in root.findall(".//widget[@class='QCheckBox']")
        if widget.attrib["name"].startswith("show")
    }
    assert checkboxes == expected
    ui_text = VIEW_PANEL_UI.read_text(encoding="utf-8")
    assert "Amplitude Sum" not in ui_text
    assert "Auxiliary" not in ui_text


def test_plot_widget_uses_whole_frames_without_scalar_history_queues():
    source = PLOT_WIDGET.read_text(encoding="utf-8")

    assert "prepare_scope_display_frame(to_plot)" in source
    assert "self.errorSignal.setData(time_s, error_signal)" in source
    assert "self.amplitudeSignalA.setData(time_s, amplitude_a_display)" in source
    assert "self.amplitudeSignalB.setData(time_s, amplitude_b_display)" in source
    assert "show_error_signal" in source
    assert "show_amplitude_a" in source
    assert "show_amplitude_b" in source
    assert "deque(maxlen=SCOPE_FRAME_EXPORT_COUNT)" in source
    assert "get_recent_display_frames" in source
    assert "amplitude_signal_a + amplitude_signal_b" not in source
    assert "auxiliary_signal" not in source


def test_psd_widget_does_not_reapply_legacy_adc_count_scaling():
    source = PSD_PLOT_WIDGET.read_text(encoding="utf-8")

    assert "from linien_gui.ui.plot_widget import V" not in source
    assert "psd / V" not in source
    assert "np.log10(psd)" in source
    assert 'units="Error / Sqrt[Hz]"' in source
