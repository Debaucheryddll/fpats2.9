import sys
import types

from migen import Signal
from migen.sim import run_simulation


def _install_misoc_csr_stub():
    try:
        __import__("misoc.interconnect.csr")
        return
    except ImportError:
        pass

    misoc = types.ModuleType("misoc")
    interconnect = types.ModuleType("misoc.interconnect")
    csr = types.ModuleType("misoc.interconnect.csr")

    class AutoCSR:
        pass

    class CSRStatus:
        def __init__(self, size, name=None, reset=0):
            self.status = Signal(size, reset=reset, name=f"{name}_status")

    class CSRStorage:
        def __init__(self, size, name=None, reset=0):
            self.storage = Signal(size, reset=reset, name=f"{name}_storage")

    csr.AutoCSR = AutoCSR
    csr.CSRStatus = CSRStatus
    csr.CSRStorage = CSRStorage
    interconnect.csr = csr
    misoc.interconnect = interconnect
    sys.modules["misoc"] = misoc
    sys.modules["misoc.interconnect"] = interconnect
    sys.modules["misoc.interconnect.csr"] = csr


_install_misoc_csr_stub()

from gateware.logic.errorsignalcalculator_1 import (
    DEMOD_CORDIC_COMPENSATION_RAW,
    ERROR_AMPLITUDE_THRESHOLD_COUNTS,
    ErrorSignalCalculator,
    amplitude_counts_to_cordic_raw,
)


WIDTH = 25
FRACTIONAL_BITS = 10
SETTLE_CYCLES = 240
GAIN_FRACTIONAL_BITS = 12
UNITY_GAIN = 1 << GAIN_FRACTIONAL_BITS
ERROR_AMPLITUDE_THRESHOLD_RAW = 1176


def test_exposes_amplitude_named_outputs_and_csrs():
    dut = ErrorSignalCalculator(width=WIDTH, fractional_bits=FRACTIONAL_BITS)

    assert hasattr(dut, "amplitude_signal_out")
    assert hasattr(dut, "amplitude_signal_a_out")
    assert hasattr(dut, "amplitude_signal_b_out")
    assert hasattr(dut, "csr_amplitude_signal_out")
    assert hasattr(dut, "csr_amplitude_signal_a_out")
    assert hasattr(dut, "csr_amplitude_signal_b_out")


def test_gain_csrs_reset_with_demod_cordic_compensation():
    dut = ErrorSignalCalculator(width=WIDTH, fractional_bits=FRACTIONAL_BITS)
    result = {}

    def bench():
        result["gain_a"] = yield dut.csr_amplitude_gain_a.storage
        result["gain_b"] = yield dut.csr_amplitude_gain_b.storage

    run_simulation(dut, bench())

    assert result == {
        "gain_a": DEMOD_CORDIC_COMPENSATION_RAW,
        "gain_b": DEMOD_CORDIC_COMPENSATION_RAW,
    }


def test_error_gate_uses_adc_equivalent_counts_threshold():
    assert ERROR_AMPLITUDE_THRESHOLD_COUNTS == 3
    assert amplitude_counts_to_cordic_raw(
        ERROR_AMPLITUDE_THRESHOLD_COUNTS, FRACTIONAL_BITS
    ) == round(3 * (1 << FRACTIONAL_BITS) * 1.646760258121 / 4)


def _simulate_static(ia, qa, ib, qb, gain_a=UNITY_GAIN, gain_b=UNITY_GAIN):
    dut = ErrorSignalCalculator(width=WIDTH, fractional_bits=FRACTIONAL_BITS)
    result = {}

    def bench():
        yield dut.i_a.eq(ia)
        yield dut.q_a.eq(qa)
        yield dut.i_b.eq(ib)
        yield dut.q_b.eq(qb)
        yield dut.csr_amplitude_gain_a.storage.eq(gain_a)
        yield dut.csr_amplitude_gain_b.storage.eq(gain_b)
        for _ in range(SETTLE_CYCLES):
            yield
        result["amplitude_a"] = yield dut.amplitude_signal_a_out
        result["amplitude_b"] = yield dut.amplitude_signal_b_out
        result["error"] = yield dut.out_e

    run_simulation(dut, bench())
    return result


def test_outputs_and_error_use_amplitude_not_power():
    result = _simulate_static(1_200_000, 1_600_000, 0, 1_000_000)

    assert result["amplitude_a"] > 0
    assert result["amplitude_b"] > 0
    assert abs(result["amplitude_a"] / result["amplitude_b"] - 2.0) < 0.002
    error = result["error"] / (2**FRACTIONAL_BITS)
    assert abs(error - 1.0 / 3.0) < 0.002


def test_ten_db_amplitude_difference_uses_amplitude_domain_error():
    result = _simulate_static(3_162_278, 0, 1_000_000, 0)

    expected = (10 ** (10 / 20) - 1) / (10 ** (10 / 20) + 1)
    error = result["error"] / (2**FRACTIONAL_BITS)
    assert abs(error - expected) < 0.003


def test_amplitude_is_quadrant_invariant():
    result = _simulate_static(3_000_000, 4_000_000, -3_000_000, -4_000_000)

    assert abs(result["amplitude_a"] - result["amplitude_b"]) <= 2
    assert abs(result["error"]) <= 1


def test_error_remains_valid_when_b_is_only_unconnected_channel_noise():
    result = _simulate_static(1_000_000, 0, 1_000, 0)

    assert result["amplitude_a"] > ERROR_AMPLITUDE_THRESHOLD_RAW
    assert result["amplitude_b"] < ERROR_AMPLITUDE_THRESHOLD_RAW
    assert result["error"] / (2**FRACTIONAL_BITS) > 0.99


def test_error_returns_to_zero_outside_main_pulse_window():
    dut = ErrorSignalCalculator(width=WIDTH, fractional_bits=FRACTIONAL_BITS)
    result = {}

    def bench():
        yield dut.i_a.eq(1_000_000)
        yield dut.q_a.eq(0)
        yield dut.i_b.eq(1_000)
        yield dut.q_b.eq(0)
        yield dut.csr_amplitude_gain_a.storage.eq(UNITY_GAIN)
        yield dut.csr_amplitude_gain_b.storage.eq(UNITY_GAIN)
        yield dut.csr_main_pulse_window_cycles.storage.eq(128)
        result["peak"] = 0
        for _ in range(SETTLE_CYCLES):
            result["peak"] = max(result["peak"], (yield dut.out_e))
            yield
        result["before"] = yield dut.out_e

        yield dut.i_a.eq(0)
        yield dut.i_b.eq(0)
        for _ in range(SETTLE_CYCLES):
            yield
        result["after"] = yield dut.out_e
        result["valid"] = yield dut.error_input_valid

    run_simulation(dut, bench())

    assert result["peak"] / (2**FRACTIONAL_BITS) > 0.99
    assert result["before"] == 0
    assert result["after"] == 0
    assert result["valid"] == 0


def test_full_scale_iq_does_not_overflow_magnitude():
    full_scale = (1 << (WIDTH - 1)) - 1
    result = _simulate_static(full_scale, full_scale, 0, 0)

    assert 0 < result["amplitude_a"] < (1 << (WIDTH - 1))
    assert result["amplitude_b"] == 0


def test_gain_b_scales_only_b_and_updates_error():
    result = _simulate_static(1_000_000, 0, 1_000_000, 0, gain_b=2 * UNITY_GAIN)

    assert abs(result["amplitude_b"] / result["amplitude_a"] - 2.0) < 0.002
    error = result["error"] / (2**FRACTIONAL_BITS)
    assert abs(error + 1.0 / 3.0) < 0.002


def test_gain_a_scales_only_a_and_updates_error():
    result = _simulate_static(1_000_000, 0, 1_000_000, 0, gain_a=3 * UNITY_GAIN)

    assert abs(result["amplitude_a"] / result["amplitude_b"] - 3.0) < 0.002
    error = result["error"] / (2**FRACTIONAL_BITS)
    assert abs(error - 0.5) < 0.002


def test_gain_can_balance_unequal_input_amplitudes():
    gain_b = round((10 ** (10 / 20)) * UNITY_GAIN)
    result = _simulate_static(3_162_278, 0, 1_000_000, 0, gain_b=gain_b)

    assert abs(result["amplitude_a"] / result["amplitude_b"] - 1.0) < 0.002
    assert abs(result["error"]) <= 1


def test_gain_product_saturates_instead_of_wrapping():
    full_scale = (1 << (WIDTH - 1)) - 1
    result = _simulate_static(
        full_scale,
        full_scale,
        0,
        0,
        gain_a=8 * UNITY_GAIN,
    )

    assert result["amplitude_a"] == (1 << WIDTH) - 1
