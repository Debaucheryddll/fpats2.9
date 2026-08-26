"""Stage 3 tests for semantic Scope CSR routing and server frame decoding."""

import sys
import types
from pathlib import Path

import numpy as np
import pytest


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
fake_rpyc.Service = object
fake_utils_server = types.ModuleType("rpyc.utils.server")
fake_utils_server.ThreadedServer = object
sys.modules.setdefault("rpyc", fake_rpyc)
sys.modules.setdefault("rpyc.utils.server", fake_utils_server)

fake_iir_coeffs = types.ModuleType("linien_server.iir_coeffs")
fake_iir_coeffs.get_params = lambda b, _a, _shift, _width: (b, [], {})
fake_iir_coeffs.make_filter = lambda *_args, **_kwargs: ([1.0], [1.0])
installed_iir_coeffs = sys.modules.setdefault(
    "linien_server.iir_coeffs", fake_iir_coeffs
)
if not hasattr(installed_iir_coeffs, "make_filter"):
    installed_iir_coeffs.make_filter = fake_iir_coeffs.make_filter

fake_pyrp3_board = types.ModuleType("pyrp3.board")
fake_pyrp3_board.RedPitaya = object
fake_pyrp3_instrument = types.ModuleType("pyrp3.instrument")
fake_pyrp3_instrument.TriggerSource = types.SimpleNamespace(ext_posedge=object())
sys.modules.setdefault("pyrp3.board", fake_pyrp3_board)
sys.modules.setdefault("pyrp3.instrument", fake_pyrp3_instrument)

from linien_common.common import (
    CONTIGUOUS_CAPTURE_POINTS,
    DISPLAY_FRAME_POINTS,
    SCOPE_BUFFER_POINTS,
)
from linien_server import csrmap
from linien_server.acquisition import (
    SCOPE_AMPLITUDE_BUFFER_OFFSET,
    SCOPE_AMPLITUDE_SHIFT,
    SCOPE_ERROR_BUFFER_OFFSET,
    SCOPE_READ_CHUNK_POINTS,
    AcquisitionService,
    _build_contiguous_scope_frame,
    _unpack_scope_pair,
)
from linien_server.registers import (
    SCOPEGEN_SIGNAL_ROUTES,
    _scopegen_selector_values,
)
from linien_server.tracking.fixed_point_utils import FixedPointConverter


SCOPE_MASK = (1 << 14) - 1


def _encode_signed_14(value: int) -> int:
    return value & SCOPE_MASK


def _pack_scope_pair(low: int, high: int) -> np.uint32:
    return np.uint32((low & SCOPE_MASK) | ((high & SCOPE_MASK) << 16))


def _pack_contiguous_sample(a: int, b: int, error: int, auxiliary: int) -> int:
    return (
        (a & SCOPE_MASK)
        | ((b & SCOPE_MASK) << 16)
        | ((error & SCOPE_MASK) << 32)
        | ((auxiliary & SCOPE_MASK) << 48)
    )


def test_contiguous_ddr_frame_decodes_all_81920_samples_without_reordering():
    indices = np.arange(CONTIGUOUS_CAPTURE_POINTS, dtype=np.int64)
    a = indices & SCOPE_MASK
    b = (indices + 17) & SCOPE_MASK
    error = (indices % 8192) - 4096
    auxiliary = 4095 - (indices % 8192)
    packed = np.asarray(
        [
            _pack_contiguous_sample(av, bv, ev, xv)
            for av, bv, ev, xv in zip(a, b, error, auxiliary)
        ],
        dtype=np.uint64,
    )

    frame = _build_contiguous_scope_frame(packed, decimation=8)

    assert frame["frame_metadata"]["point_count"] == 81920
    assert frame["frame_metadata"]["continuity_verified"] is True
    np.testing.assert_array_equal(frame["error_signal"], error.astype(np.int16))
    np.testing.assert_array_equal(
        frame["auxiliary_signal"], auxiliary.astype(np.int16)
    )
    assert np.all(np.diff(frame["error_signal"][:4096]) == 1)


class FakeScope:
    def __init__(self, amplitude_words, error_words):
        self.buffers = {
            SCOPE_AMPLITUDE_BUFFER_OFFSET: np.asarray(
                amplitude_words, dtype=np.uint32
            ),
            SCOPE_ERROR_BUFFER_OFFSET: np.asarray(error_words, dtype=np.uint32),
        }
        self.read_calls = []

    def reads(self, byte_address, data_length):
        base = (
            SCOPE_ERROR_BUFFER_OFFSET
            if byte_address >= SCOPE_ERROR_BUFFER_OFFSET
            else SCOPE_AMPLITUDE_BUFFER_OFFSET
        )
        start = (byte_address - base) // 4
        self.read_calls.append((base, start, data_length))
        return self.buffers[base][start : start + data_length]


def _make_service(amplitude_words, error_words):
    service = object.__new__(AcquisitionService)
    service.red_pitaya = types.SimpleNamespace(
        scope=FakeScope(amplitude_words, error_words)
    )
    return service


def test_csrmap_selector_addresses_and_signal_indices_match_gateware_order():
    expected_routes = {
        "scopegen_amplitude_a_sel": "err_calc_amplitude_signal_a_out",
        "scopegen_amplitude_b_sel": "err_calc_amplitude_signal_b_out",
        "scopegen_error_signal_q10_sel": "err_calc_out_e",
        "scopegen_auxiliary_signal_sel": "zero",
    }

    assert SCOPEGEN_SIGNAL_ROUTES == expected_routes
    assert _scopegen_selector_values() == {
        "scopegen_amplitude_a_sel": 9,
        "scopegen_amplitude_b_sel": 10,
        "scopegen_error_signal_q10_sel": 7,
        "scopegen_auxiliary_signal_sel": 0,
    }
    assert [csrmap.csr[name] for name in expected_routes] == [
        (6, 0x013, 4, True),
        (6, 0x014, 4, True),
        (6, 0x015, 4, True),
        (6, 0x016, 4, True),
    ]
    assert csrmap.csr["err_calc_amplitude_signal_a_out_clr"] == (
        9,
        0x02C,
        1,
        True,
    )
    assert csrmap.csr["err_calc_amplitude_signal_b_out_min"] == (
        9,
        0x03A,
        25,
        False,
    )


def test_unpack_scope_pair_applies_signedness_per_channel():
    amplitude_word = _pack_scope_pair(8192, 16383)
    error_word = _pack_scope_pair(_encode_signed_14(-341), 0)

    amplitude_a, amplitude_b = _unpack_scope_pair(
        [amplitude_word], low_signed=False, high_signed=False
    )
    error, auxiliary = _unpack_scope_pair(
        [error_word], low_signed=True, high_signed=True
    )

    assert amplitude_a.dtype == np.uint16
    assert amplitude_b.dtype == np.uint16
    assert amplitude_a.tolist() == [8192]
    assert amplitude_b.tolist() == [16383]
    assert error.dtype == np.int16
    assert error.tolist() == [-341]
    assert auxiliary.tolist() == [0]


def test_four_channel_read_wraps_at_the_full_16384_point_scope_depth():
    amplitude_words = np.array(
        [_pack_scope_pair(i, i + 100) for i in range(SCOPE_BUFFER_POINTS)],
        dtype=np.uint32,
    )
    error_words = np.array(
        [
            _pack_scope_pair(_encode_signed_14(-i), 0)
            for i in range(SCOPE_BUFFER_POINTS)
        ],
        dtype=np.uint32,
    )
    service = _make_service(amplitude_words, error_words)

    channels = service.read_scope_frame_channels(
        SCOPE_BUFFER_POINTS - 2, data_length=4
    )

    assert channels["amplitude_a"].tolist() == [16382, 16383, 0, 1]
    assert channels["amplitude_b"].tolist() == [98, 99, 100, 101]
    assert channels["error_signal_q10"].tolist() == [2, 1, 0, -1]
    assert channels["auxiliary_signal"].tolist() == [0, 0, 0, 0]
    assert service.red_pitaya.scope.read_calls == [
        (SCOPE_AMPLITUDE_BUFFER_OFFSET, SCOPE_BUFFER_POINTS - 2, 2),
        (SCOPE_AMPLITUDE_BUFFER_OFFSET, 0, 2),
        (SCOPE_ERROR_BUFFER_OFFSET, SCOPE_BUFFER_POINTS - 2, 2),
        (SCOPE_ERROR_BUFFER_OFFSET, 0, 2),
    ]


def test_full_scope_frame_uses_four_fixed_4096_word_reads_per_buffer():
    amplitude_words = np.array(
        [_pack_scope_pair(i, i + 1) for i in range(SCOPE_BUFFER_POINTS)],
        dtype=np.uint32,
    )
    error_words = np.array(
        [
            _pack_scope_pair(_encode_signed_14(-i), 0)
            for i in range(SCOPE_BUFFER_POINTS)
        ],
        dtype=np.uint32,
    )
    service = _make_service(amplitude_words, error_words)
    start = SCOPE_BUFFER_POINTS - 2

    channels = service.read_scope_frame_channels(start)

    assert channels["amplitude_a"][:4].tolist() == [16382, 16383, 0, 1]
    assert channels["error_signal_q10"][:4].tolist() == [2, 1, 0, -1]
    expected_calls = []
    for base in (SCOPE_AMPLITUDE_BUFFER_OFFSET, SCOPE_ERROR_BUFFER_OFFSET):
        expected_calls.extend(
            (base, chunk_start, SCOPE_READ_CHUNK_POINTS)
            for chunk_start in range(
                0, SCOPE_BUFFER_POINTS, SCOPE_READ_CHUNK_POINTS
            )
        )
    assert service.red_pitaya.scope.read_calls == expected_calls
    assert all(
        length <= SCOPE_READ_CHUNK_POINTS
        for _base, _start, length in service.red_pitaya.scope.read_calls
    )


def test_display_frame_contains_four_16384_point_arrays_and_metadata():
    amplitude_words = np.full(
        SCOPE_BUFFER_POINTS, _pack_scope_pair(3, 5), dtype=np.uint32
    )
    error_words = np.full(
        SCOPE_BUFFER_POINTS,
        _pack_scope_pair(_encode_signed_14(-341), 0),
        dtype=np.uint32,
    )
    service = _make_service(amplitude_words, error_words)

    frame = service.read_scope_display_frame(
        0,
        decimation=8,
        sequence=17,
        trigger_source="software_immediate",
        timestamp_utc="2026-08-18T00:00:00+00:00",
    )

    assert len(frame["amplitude_signal_a"]) == DISPLAY_FRAME_POINTS
    assert len(frame["amplitude_signal_b"]) == DISPLAY_FRAME_POINTS
    assert len(frame["error_signal"]) == DISPLAY_FRAME_POINTS
    assert len(frame["auxiliary_signal"]) == DISPLAY_FRAME_POINTS
    assert np.all(frame["error_signal"] == -341)
    assert np.all(frame["auxiliary_signal"] == 0)
    assert frame["error_signal"].dtype == np.int16
    expected_a = FixedPointConverter.cordic_magnitude_to_amplitude(
        3 << SCOPE_AMPLITUDE_SHIFT, 25, 10
    )
    expected_b = FixedPointConverter.cordic_magnitude_to_amplitude(
        5 << SCOPE_AMPLITUDE_SHIFT, 25, 10
    )
    assert np.allclose(frame["amplitude_signal_a"], expected_a)
    assert np.allclose(frame["amplitude_signal_b"], expected_b)
    assert frame["frame_metadata"] == {
        "frame_type": "display",
        "sequence": 17,
        "point_count": DISPLAY_FRAME_POINTS,
        "decimation": 8,
        "sample_interval_s": 8 / 125_000_000,
        "trigger_source": "software_immediate",
        "timestamp_utc": "2026-08-18T00:00:00+00:00",
        "error_fractional_bits": 10,
        "amplitude_storage_shift": SCOPE_AMPLITUDE_SHIFT,
    }


def test_scope_reader_rejects_lengths_beyond_physical_buffer():
    service = _make_service(
        np.zeros(SCOPE_BUFFER_POINTS, dtype=np.uint32),
        np.zeros(SCOPE_BUFFER_POINTS, dtype=np.uint32),
    )

    with pytest.raises(ValueError, match="Scope read length"):
        service.read_scope_frame_channels(0, SCOPE_BUFFER_POINTS + 1)
