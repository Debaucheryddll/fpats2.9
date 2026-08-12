import importlib.util
import sys
import types
import xml.etree.ElementTree as ET
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GUI_ROOT = PROJECT_ROOT / "linien-gui"


def test_amplitude_formatter_uses_three_decimals_and_rejects_invalid_values():
    common_path = (
        PROJECT_ROOT / "linien-common" / "linien_common" / "common.py"
    )
    common_spec = importlib.util.spec_from_file_location(
        "linien_common.common", common_path
    )
    assert common_spec is not None
    assert common_spec.loader is not None
    common_module = importlib.util.module_from_spec(common_spec)
    common_spec.loader.exec_module(common_module)

    common_package = types.ModuleType("linien_common")
    common_package.__path__ = []
    previous_common_package = sys.modules.get("linien_common")
    previous_common_module = sys.modules.get("linien_common.common")
    sys.modules["linien_common"] = common_package
    sys.modules["linien_common.common"] = common_module

    calibration_path = GUI_ROOT / "linien_gui" / "voltage_calibration.py"
    calibration_spec = importlib.util.spec_from_file_location(
        "linien_gui.voltage_calibration", calibration_path
    )
    assert calibration_spec is not None
    assert calibration_spec.loader is not None
    calibration = importlib.util.module_from_spec(calibration_spec)
    calibration_spec.loader.exec_module(calibration)

    package = types.ModuleType("linien_gui")
    package.__path__ = []
    sys.modules["linien_gui"] = package
    sys.modules["linien_gui.voltage_calibration"] = calibration

    module_path = GUI_ROOT / "linien_gui" / "amplitude_display.py"
    assert module_path.exists()
    spec = importlib.util.spec_from_file_location("amplitude_display", module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        if previous_common_module is None:
            sys.modules.pop("linien_common.common", None)
        else:
            sys.modules["linien_common.common"] = previous_common_module
        if previous_common_package is None:
            sys.modules.pop("linien_common", None)
        else:
            sys.modules["linien_common"] = previous_common_package
        sys.modules.pop("linien_gui.voltage_calibration", None)
        sys.modules.pop("linien_gui", None)

    assert module.format_amplitude_value(module.AMPLITUDE_COUNTS_PER_VOLT) == "1.000"
    assert module.format_amplitude_value(0) == "0.000"
    assert module.format_amplitude_value(1.5) == "0.000"
    assert module.format_amplitude_value(1.999) == "0.000"
    floor_counts = module.AMPLITUDE_COUNTS_PER_VOLT * 0.001
    assert module.format_amplitude_value(floor_counts - 0.0001) == "0.000"
    assert module.format_amplitude_value(floor_counts) == "0.001"
    assert module.format_amplitude_value(None) == "-"
    assert module.format_amplitude_value(float("nan")) == "-"
    assert module.format_amplitude_value(-1) == "-"
    assert module.format_amplitude_value("invalid") == "-"


def test_runtime_status_contains_only_active_amplitude_and_control_fields():
    ui_path = GUI_ROOT / "linien_gui" / "ui" / "main_window.ui"
    root = ET.parse(ui_path).getroot()
    grid = root.find(".//layout[@name='gridLayout_runtimeStatus']")
    assert grid is not None

    rows = {}
    texts = {}
    for item in grid.findall("./item"):
        widget = item.find("./widget")
        if widget is None:
            continue
        name = widget.attrib["name"]
        rows[name] = int(item.attrib["row"])
        text_node = widget.find("./property[@name='text']/string")
        if text_node is not None:
            texts[name] = text_node.text

    assert texts["label_amplitude_a"] == "Amplitude A (Vpp):"
    assert texts["label_amplitude_b"] == "Amplitude B (Vpp):"
    assert texts["label_amplitude_sum"] == "Amplitude A+B (Vpp):"
    assert texts["label_kalman_running"] == "Kalman status:"
    assert texts["label_kalman_measurement_mode"] == "Kalman mode:"
    assert texts["label_kalman_input_time_offset"] == (
        "Kalman input Δt (fs):"
    )
    assert texts["label_kalman_estimated_time_offset"] == (
        "Kalman estimated Δt (fs):"
    )
    assert texts["label_kalman_time_uncertainty"] == (
        "Kalman uncertainty (fs):"
    )
    assert rows["amplitudeAValueLabel"] == rows["label_amplitude_a"]
    assert rows["amplitudeBValueLabel"] == rows["label_amplitude_b"]
    assert rows["amplitudeSumValueLabel"] == rows["label_amplitude_sum"]
    assert rows["kalmanRunningValueLabel"] == rows["label_kalman_running"]
    assert (
        rows["kalmanMeasurementModeValueLabel"]
        == rows["label_kalman_measurement_mode"]
    )
    assert (
        rows["kalmanInputTimeOffsetValueLabel"]
        == rows["label_kalman_input_time_offset"]
    )
    assert (
        rows["kalmanEstimatedTimeOffsetValueLabel"]
        == rows["label_kalman_estimated_time_offset"]
    )
    assert (
        rows["kalmanTimeUncertaintyValueLabel"]
        == rows["label_kalman_time_uncertainty"]
    )
    assert texts["label_amplitude_sum_threshold"] == (
        "Amplitude A+B threshold (counts):"
    )
    assert (
        rows["amplitudeSumThresholdValueLabel"]
        == rows["label_amplitude_sum_threshold"]
    )
    assert "label_power_a" not in rows
    assert "label_power_b" not in rows
    assert "kalmanXValueLabel" not in rows
    assert "kalmanFValueLabel" not in rows
    assert "kalmanTValueLabel" not in rows
    assert "scanTrackerTimeValueLabel" not in rows
    assert "pidKpValueLabel" not in rows
    assert "pidKiValueLabel" not in rows
    assert "pidKdValueLabel" not in rows
    assert "pidOutputValueLabel" not in rows
    assert "TextLabel" not in ui_path.read_text(encoding="utf-8")


def test_main_window_reads_and_displays_scalar_amplitudes():
    source_path = GUI_ROOT / "linien_gui" / "ui" / "main_window.py"
    source = source_path.read_text(encoding="utf-8")

    assert 'to_plot.get("amplitude_signal_a")' in source
    assert 'to_plot.get("amplitude_signal_b")' in source
    assert 'to_plot.get("amplitude_signal")' in source
    assert 'to_plot.get("amplitude_sum_threshold")' in source
    assert 'to_plot.get("kalman_running")' in source
    assert 'to_plot.get("kalman_measurement_mode")' in source
    assert 'to_plot.get("kalman_input_time_offset_fs")' in source
    assert 'to_plot.get("kalman_estimated_time_offset_fs")' in source
    assert 'to_plot.get("kalman_time_uncertainty_fs")' in source
    assert "self.amplitudeAValueLabel.setText(" in source
    assert "self.amplitudeBValueLabel.setText(" in source
    assert "self.amplitudeSumValueLabel.setText(" in source
    assert "self.amplitudeSumThresholdValueLabel.setText(" in source
    assert "self.kalmanRunningValueLabel.setText(" in source
    assert "self.kalmanMeasurementModeValueLabel.setText(" in source
    assert "self.kalmanInputTimeOffsetValueLabel.setText(" in source
    assert "self.kalmanEstimatedTimeOffsetValueLabel.setText(" in source
    assert "self.kalmanTimeUncertaintyValueLabel.setText(" in source
    assert "_format_value(kalman_time_uncertainty_fs, decimals=5)" in source
    assert source.count("format_amplitude_value(") >= 3


def test_gui_exposes_only_one_amplitude_sum_threshold_control():
    ui_path = GUI_ROOT / "linien_gui" / "ui" / "locking_panel.ui"
    root = ET.parse(ui_path).getroot()
    labels = [
        node.text
        for node in root.findall(".//property[@name='text']/string")
    ]

    assert labels.count("Amplitude A+B threshold (counts)") == 1
    assert "Scan power threshold" not in labels
    assert root.find(".//widget[@name='scanPowerThresholdSpinBox']") is None
