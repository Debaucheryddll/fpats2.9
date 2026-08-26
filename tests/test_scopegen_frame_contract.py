"""Contract tests for the semantic four-channel ScopeGen frame."""

from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]

SCOPE_STORAGE_BITS = 14
SCOPE_SIGNAL_BITS = 25
SCOPE_SIGNAL_SHIFT = SCOPE_SIGNAL_BITS - SCOPE_STORAGE_BITS
SCOPE_BUFFER_POINTS = 16_384
DISPLAY_FRAME_POINTS = 16_384
RAW_PSD_POINTS = 16_384
ERROR_Q_FRACTIONAL_BITS = 10

SCOPE_CHANNEL_NAMES = (
    "amplitude_a",
    "amplitude_b",
    "error_signal_q10",
    "auxiliary_signal",
)

SCOPE_MEMORY_LAYOUT = {
    0x10000: ("amplitude_a", "amplitude_b"),
    0x20000: ("error_signal_q10", "auxiliary_signal"),
}

def encode_signed(value: int, width: int) -> int:
    minimum = -(1 << (width - 1))
    maximum = (1 << (width - 1)) - 1
    if not minimum <= value <= maximum:
        raise ValueError(f"{value} does not fit signed {width}-bit storage")
    return value & ((1 << width) - 1)


def decode_signed(raw_value: int, width: int) -> int:
    raw_value &= (1 << width) - 1
    sign_bit = 1 << (width - 1)
    return raw_value - (1 << width) if raw_value & sign_bit else raw_value


def amplitude_raw_to_scope(raw_value: int) -> int:
    """Map a 25-bit unsigned amplitude to its unsigned 14-bit Scope value."""

    if not 0 <= raw_value < (1 << SCOPE_SIGNAL_BITS):
        raise ValueError("amplitude must be an unsigned 25-bit value")
    return raw_value >> SCOPE_SIGNAL_SHIFT


def pack_scope_pair(low_channel: int, high_channel: int) -> int:
    """Pack two 14-bit channels using the existing Red Pitaya word layout."""

    mask = (1 << SCOPE_STORAGE_BITS) - 1
    return (low_channel & mask) | ((high_channel & mask) << 16)


def unpack_scope_pair_unsigned(word: int) -> tuple[int, int]:
    mask = (1 << SCOPE_STORAGE_BITS) - 1
    return word & mask, (word >> 16) & mask


def test_stage_1_channel_order_and_memory_layout_are_fixed():
    assert SCOPE_CHANNEL_NAMES == (
        "amplitude_a",
        "amplitude_b",
        "error_signal_q10",
        "auxiliary_signal",
    )
    assert SCOPE_MEMORY_LAYOUT == {
        0x10000: ("amplitude_a", "amplitude_b"),
        0x20000: ("error_signal_q10", "auxiliary_signal"),
    }


@pytest.mark.parametrize("error_q10", [-1024, -1, 0, 1, 341, 1024])
def test_q10_error_round_trips_every_stored_integer(error_q10):
    packed = encode_signed(error_q10, SCOPE_STORAGE_BITS)

    assert decode_signed(packed, SCOPE_STORAGE_BITS) == error_q10
    assert decode_signed(packed, SCOPE_STORAGE_BITS) / (
        1 << ERROR_Q_FRACTIONAL_BITS
    ) == error_q10 / 1024


@pytest.mark.parametrize(
    ("raw_25bit", "scope_u14"),
    [
        (0, 0),
        (8191 << SCOPE_SIGNAL_SHIFT, 8191),
        (8192 << SCOPE_SIGNAL_SHIFT, 8192),
        (16383 << SCOPE_SIGNAL_SHIFT, 16383),
        ((1 << SCOPE_SIGNAL_BITS) - 1, 16383),
    ],
)
def test_unsigned_amplitude_uses_the_full_14_bit_scope_range(
    raw_25bit, scope_u14
):
    assert amplitude_raw_to_scope(raw_25bit) == scope_u14


def test_unsigned_amplitude_8192_is_not_sign_extended():
    amplitude_a = 8192
    amplitude_b = 16383
    word = pack_scope_pair(amplitude_a, amplitude_b)

    assert unpack_scope_pair_unsigned(word) == (amplitude_a, amplitude_b)
    assert decode_signed(amplitude_a, SCOPE_STORAGE_BITS) == -8192


def test_existing_scope_word_layout_packs_ab_and_error_aux_pairs():
    amplitude_word = pack_scope_pair(8192, 16383)
    error_word = pack_scope_pair(encode_signed(-341, 14), 0)

    assert unpack_scope_pair_unsigned(amplitude_word) == (8192, 16383)
    raw_error, auxiliary = unpack_scope_pair_unsigned(error_word)
    assert decode_signed(raw_error, 14) == -341
    assert auxiliary == 0


def test_display_and_raw_point_counts_are_independent():
    assert DISPLAY_FRAME_POINTS == 16384
    assert RAW_PSD_POINTS == SCOPE_BUFFER_POINTS == 16384


def test_scopegen_python_uses_semantic_channel_names():
    source = (
        PROJECT_ROOT / "gateware" / "lowlevel" / "scopegen.py"
    ).read_text(encoding="utf-8")

    assert "amplitude_a = Signal" in source
    assert "amplitude_b = Signal" in source
    assert "error_signal_q10 = Signal" in source
    assert "auxiliary_signal = Signal" in source
    assert "self.signal_in = (" in source
    assert "adc_a = Signal" not in source
    assert "adc_b = Signal" not in source


def test_scopegen_verilog_uses_semantic_ports_and_buffers():
    source = (
        PROJECT_ROOT / "gateware" / "verilog" / "red_pitaya_scope.v"
    ).read_text(encoding="utf-8")

    for name in SCOPE_CHANNEL_NAMES:
        assert f"{name}_i" in source
        assert f"{name}_buf" in source
    assert "input      [ 14-1: 0] adc_a_i" not in source
    assert "input      [ 14-1: 0] adc_b_i" not in source


def test_scopegen_verilog_does_not_treat_amplitudes_as_signed():
    source = (
        PROJECT_ROOT / "gateware" / "verilog" / "red_pitaya_scope.v"
    ).read_text(encoding="utf-8")

    assert "$signed(amplitude_a_filt_out)" not in source
    assert "$signed(amplitude_b_filt_out)" not in source
    assert "amplitude_a_sum" in source
    assert "amplitude_b_sum" in source


def test_error_calculator_exports_individual_amplitudes_to_scope_selector():
    source = (
        PROJECT_ROOT
        / "gateware"
        / "logic"
        / "errorsignalcalculator_1.py"
    ).read_text(encoding="utf-8")
    signal_out_block = source.split("self.signal_out = [", 1)[1].split("]", 1)[0]

    assert "self.out_e" in signal_out_block
    assert "self.amplitude_signal_a_out" in signal_out_block
    assert "self.amplitude_signal_b_out" in signal_out_block


def test_csrmap_uses_semantic_scope_selector_names():
    source = (
        PROJECT_ROOT / "linien-server" / "linien_server" / "csrmap.py"
    ).read_text(encoding="utf-8")

    expected = (
        "scopegen_amplitude_a_sel",
        "scopegen_amplitude_b_sel",
        "scopegen_error_signal_q10_sel",
        "scopegen_auxiliary_signal_sel",
    )
    legacy = (
        "scopegen_adc_a_sel",
        "scopegen_adc_b_sel",
        "scopegen_adc_a_q_sel",
        "scopegen_adc_b_q_sel",
    )
    for name in expected:
        assert name in source
    for name in legacy:
        assert name not in source


def test_common_declares_full_depth_scope_frame_lengths():
    source = (
        PROJECT_ROOT / "linien-common" / "linien_common" / "common.py"
    ).read_text(encoding="utf-8")

    assert "SCOPE_BUFFER_POINTS = 16384" in source
    assert "DISPLAY_FRAME_POINTS = 16384" in source
    assert "RAW_PSD_POINTS = 16384" in source
