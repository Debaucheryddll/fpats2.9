import sys
import types
import unittest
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
sys.modules.setdefault("rpyc", fake_rpyc)

fake_iir_coeffs = types.ModuleType("linien_server.iir_coeffs")
fake_iir_coeffs.make_filter = lambda *_args, **_kwargs: ([1], [1])
sys.modules.setdefault("linien_server.iir_coeffs", fake_iir_coeffs)

from linien_server.parameters import Parameters
from linien_server.registers import Registers


class FakeAcquisition:
    def __init__(self):
        self.writes = {}
        self.sweep_speed = None
        self.raw_acquisition_settings = None
        self.recorded_modulation_frequencies = []

    def exposed_set_csr(self, key, value):
        self.writes[key] = int(value)

    def exposed_set_sweep_speed(self, value):
        self.sweep_speed = value

    def exposed_set_raw_acquisition(self, *settings):
        self.raw_acquisition_settings = settings

    def exposed_set_iir_csr(self, *args):
        pass

    def exposed_record_fast_a_iq_average(self, modulation_frequency):
        self.recorded_modulation_frequencies.append(modulation_frequency)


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


class SineSourceRegisterMappingTest(unittest.TestCase):
    def test_sine_source_frequency_and_amplitude_use_separate_registers(self):
        parameters = Parameters()
        parameters.sine_source_frequency.value = 123456
        parameters.sine_source_amplitude.value = 3456

        registers = make_registers(parameters)

        registers.write_registers()

        self.assertEqual(registers.acquisition.writes["sine_source_phase_inc"], 123456)
        self.assertEqual(registers.acquisition.writes["sine_source_amplitude"], 3456)

    def test_sine_source_a_am_frequency_uses_b_channel_parameter(self):
        parameters = Parameters()
        parameters.sine_source_am_frequency.value = 111
        parameters.sine_source_a_am_frequency.value = 222

        registers = make_registers(parameters)

        registers.write_registers()

        self.assertEqual(registers.acquisition.writes["sine_source_am_phase_inc"], 111)
        self.assertEqual(
            registers.acquisition.writes["sine_source_a_am_phase_inc"], 111
        )

    def test_modulation_frequency_change_does_not_record_fast_a_iq(self):
        parameters = Parameters()
        registers = make_registers(parameters)
        parameters.modulation_frequency.value += 12345

        registers.write_registers()

        self.assertEqual(registers.acquisition.recorded_modulation_frequencies, [])


if __name__ == "__main__":
    unittest.main()
