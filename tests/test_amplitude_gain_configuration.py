import sys
import types
import re
import xml.etree.ElementTree as ET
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

fake_rpyc = types.ModuleType("rpyc")
fake_rpyc.connect = lambda *_args, **_kwargs: None
fake_rpyc.Service = object
sys.modules.setdefault("rpyc", fake_rpyc)
fake_rpyc_utils_server = types.ModuleType("rpyc.utils.server")
fake_rpyc_utils_server.ThreadedServer = object
sys.modules.setdefault("rpyc.utils.server", fake_rpyc_utils_server)

fake_iir_coeffs = types.ModuleType("linien_server.iir_coeffs")
fake_iir_coeffs.make_filter = lambda *_args, **_kwargs: ([1], [1])
fake_iir_coeffs.get_params = lambda b, _a, _shift, _width: (b, [], {})
sys.modules.setdefault("linien_server.iir_coeffs", fake_iir_coeffs)

from linien_server import csrmap
from linien_server.parameters import Parameters
from linien_server.registers import Registers


GAIN_FRACTIONAL_BITS = 12
UNITY_GAIN = 1 << GAIN_FRACTIONAL_BITS
CORDIC_CIRCULAR_GAIN = 1.646760258121


def compensated_gain_raw(gain):
    return round(gain * UNITY_GAIN / CORDIC_CIRCULAR_GAIN)


class FakeAcquisition:
    def __init__(self):
        self.writes = {}

    def exposed_set_csr(self, key, value):
        self.writes[key] = int(value)

    def exposed_set_sweep_speed(self, _value):
        pass

    def exposed_set_raw_acquisition(self, *_settings):
        pass

    def exposed_set_iir_csr(self, *_args):
        pass

    def exposed_record_fast_a_iq_average(self, _modulation_frequency):
        pass


class FakeControl:
    def __init__(self):
        self._cached_data = {}
        self.exposed_is_locked = False


def make_registers(parameters):
    registers = object.__new__(Registers)
    registers.parameters = parameters
    registers.control = FakeControl()
    registers.acquisition = FakeAcquisition()
    registers._last_sweep_speed = None
    registers._last_raw_acquisition_settings = None
    registers._last_recorded_modulation_frequency = int(
        parameters.modulation_frequency.value
    )
    registers._iir_cache = {}
    return registers


def test_amplitude_gain_parameters_default_to_unity():
    parameters = Parameters()

    for parameter in (
        parameters.amplitude_gain_a,
        parameters.amplitude_gain_b,
    ):
        assert parameter.value == 1.0
        assert parameter.min == 0.0
        assert parameter.max == 8.0
        assert parameter.restorable
        assert parameter.loggable


def test_amplitude_gain_csrs_are_writable_q4_12_words():
    for name in (
        "err_calc_amplitude_gain_a",
        "err_calc_amplitude_gain_b",
    ):
        _bank, _address, width, writable = csrmap.csr[name]
        assert width == 16
        assert writable


def test_registers_encode_gains_with_demod_cordic_compensation():
    parameters = Parameters()
    parameters.amplitude_gain_a.value = 3.162
    parameters.amplitude_gain_b.value = 0.5
    registers = make_registers(parameters)

    registers.write_registers()

    assert registers.acquisition.writes[
        "err_calc_amplitude_gain_a"
    ] == compensated_gain_raw(3.162)
    assert registers.acquisition.writes[
        "err_calc_amplitude_gain_b"
    ] == compensated_gain_raw(0.5)


def test_main_pulse_parameters_have_stage12_defaults():
    parameters = Parameters()

    assert parameters.main_pulse_threshold.value == 200
    assert parameters.main_pulse_threshold.min == 1
    assert parameters.main_pulse_threshold.max == 32767
    assert parameters.main_pulse_window_us.value == 16.0
    assert parameters.main_pulse_window_us.min == 0.1
    assert parameters.main_pulse_window_us.max == 1000.0


def test_registers_encode_main_pulse_threshold_and_window():
    parameters = Parameters()
    parameters.main_pulse_threshold.value = 200
    parameters.main_pulse_window_us.value = 16.0
    registers = make_registers(parameters)

    registers.write_registers()

    assert registers.acquisition.writes[
        "err_calc_main_pulse_threshold"
    ] == round(200 * (1 << 10) * CORDIC_CIRCULAR_GAIN / 4)
    assert registers.acquisition.writes[
        "err_calc_main_pulse_window_cycles"
    ] == 2000


def test_main_pulse_csrs_match_stage12_contract():
    assert csrmap.csr["err_calc_main_pulse_threshold"][2:] == (24, True)
    assert csrmap.csr["err_calc_main_pulse_window_cycles"][2:] == (17, True)


def test_general_panel_exposes_two_amplitude_gain_spin_boxes():
    ui_path = PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "general_panel.ui"
    root = ET.parse(ui_path).getroot()

    for widget_name in ("amplitudeGainASpinBox", "amplitudeGainBSpinBox"):
        widget = root.find(f".//widget[@name='{widget_name}']")
        assert widget is not None
        assert widget.attrib["class"] == "QDoubleSpinBox"

        expected = {
            "minimum": ("double", 0.0),
            "maximum": ("double", 8.0),
            "decimals": ("number", 3),
            "singleStep": ("double", 0.001),
            "value": ("double", 1.0),
            "keyboardTracking": ("bool", "false"),
        }
        for property_name, (value_tag, expected_value) in expected.items():
            value_node = widget.find(f"./property[@name='{property_name}']/{value_tag}")
            assert value_node is not None
            if value_tag == "number":
                assert int(value_node.text) == expected_value
            elif value_tag == "double":
                assert float(value_node.text) == expected_value
            else:
                assert value_node.text == expected_value


def test_general_panel_exposes_main_pulse_controls():
    ui_path = PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "general_panel.ui"
    root = ET.parse(ui_path).getroot()

    threshold = root.find(".//widget[@name='mainPulseThresholdSpinBox']")
    window = root.find(".//widget[@name='mainPulseWindowUsSpinBox']")

    assert threshold is not None
    assert threshold.attrib["class"] == "QSpinBox"
    assert int(threshold.find("./property[@name='minimum']/number").text) == 1
    assert int(threshold.find("./property[@name='maximum']/number").text) == 32767
    assert int(threshold.find("./property[@name='value']/number").text) == 200

    assert window is not None
    assert window.attrib["class"] == "QDoubleSpinBox"
    assert float(window.find("./property[@name='minimum']/double").text) == 0.1
    assert float(window.find("./property[@name='maximum']/double").text) == 1000.0
    assert float(window.find("./property[@name='value']/double").text) == 16.0


def test_general_panel_binds_both_amplitude_gain_parameters():
    panel_path = PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "general_panel.py"
    source = panel_path.read_text(encoding="utf-8")

    for channel, widget_name in (
        ("a", "amplitudeGainASpinBox"),
        ("b", "amplitudeGainBSpinBox"),
    ):
        assert re.search(
            rf"param2ui\(\s*self\.parameters\.amplitude_gain_{channel},"
            rf"\s*self\.{widget_name}",
            source,
        )
        assert re.search(
            rf"self\.{widget_name}\.valueChanged\.connect\(\s*"
            rf"self\.on_amplitude_gain_{channel}_changed\s*\)",
            source,
        )
        assert f"def on_amplitude_gain_{channel}_changed(self, value)" in source


def test_general_panel_binds_main_pulse_parameters():
    panel_path = PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "general_panel.py"
    source = panel_path.read_text(encoding="utf-8")

    for parameter_name, widget_name in (
        ("main_pulse_threshold", "mainPulseThresholdSpinBox"),
        ("main_pulse_window_us", "mainPulseWindowUsSpinBox"),
    ):
        assert re.search(
            rf"param2ui\(\s*self\.parameters\.{parameter_name},"
            rf"\s*self\.{widget_name}",
            source,
        )
