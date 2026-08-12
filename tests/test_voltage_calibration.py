import importlib.util
import sys
import types
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GUI_PACKAGE = PROJECT_ROOT / "linien-gui" / "linien_gui"


def _load_calibration_module():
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
    previous_package = sys.modules.get("linien_common")
    previous_common = sys.modules.get("linien_common.common")
    sys.modules["linien_common"] = common_package
    sys.modules["linien_common.common"] = common_module

    module_path = GUI_PACKAGE / "voltage_calibration.py"
    spec = importlib.util.spec_from_file_location("voltage_calibration", module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        if previous_package is None:
            sys.modules.pop("linien_common", None)
        else:
            sys.modules["linien_common"] = previous_package
        if previous_common is None:
            sys.modules.pop("linien_common.common", None)
        else:
            sys.modules["linien_common.common"] = previous_common
    return module


def test_sine_source_vpp_conversion_matches_scope_fit():
    calibration = _load_calibration_module()
    measured_output_gain = 1.3161235955056179
    old_counts_per_vpp = 4095.75
    assert calibration.SINE_SOURCE_COUNTS_PER_VPP == 3110.0

    for requested_vpp in (0.6, 0.8, 1.6):
        raw_value = calibration.sine_source_vpp_to_raw(requested_vpp)
        modeled_scope_vpp = (
            raw_value / old_counts_per_vpp * measured_output_gain
        )
        assert modeled_scope_vpp == pytest.approx(requested_vpp, abs=0.002)
        assert calibration.sine_source_raw_to_vpp(raw_value) == pytest.approx(
            requested_vpp
        )


def test_amplitude_calibration_is_referenced_to_actual_scope_volts():
    calibration = _load_calibration_module()

    assert calibration.AMPLITUDE_COUNTS_PER_VOLT == pytest.approx(
        2788.491911042814
    )


def test_both_sine_sources_use_the_calibrated_vpp_conversion():
    source = (GUI_PACKAGE / "ui" / "modulation_sweep_panel.py").read_text(
        encoding="utf-8"
    )

    assert source.count("            sine_source_raw_to_vpp,") == 4
    assert source.count("sine_source_vpp_to_raw(self.") == 4


def test_error_signal_display_uses_q10_normalization():
    calibration = _load_calibration_module()

    assert calibration.ERROR_SIGNAL_COUNTS_PER_UNIT == 1024

    plot_source = (GUI_PACKAGE / "ui" / "plot_widget.py").read_text(
        encoding="utf-8"
    )
    main_window_source = (GUI_PACKAGE / "ui" / "main_window.py").read_text(
        encoding="utf-8"
    )

    assert "error_series / ERROR_SIGNAL_COUNTS_PER_UNIT" in plot_source
    assert "float(value) / ERROR_SIGNAL_COUNTS_PER_UNIT" in main_window_source


def test_fpga_sine_sources_use_matching_calibrated_processing():
    linien_module_source = (
        PROJECT_ROOT / "gateware" / "linien_module.py"
    ).read_text(encoding="utf-8")

    assert linien_module_source.count(
        "amplitude_reset=SINE_SOURCE_DEFAULT_AMPLITUDE_RAW"
    ) == 2
    assert "use_am_modulation=False" not in linien_module_source
