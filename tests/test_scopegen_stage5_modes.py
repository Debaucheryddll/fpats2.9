"""Stage 5 tests for semantic raw/PSD mode separation."""

import sys
import types
from pathlib import Path
from threading import Event, Lock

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

fake_pyrp3_board = types.ModuleType("pyrp3.board")
fake_pyrp3_board.RedPitaya = object
fake_pyrp3_instrument = types.ModuleType("pyrp3.instrument")
fake_pyrp3_instrument.TriggerSource = types.SimpleNamespace(
    none=0, immediately=1, ext_posedge=6
)
sys.modules.setdefault("pyrp3.board", fake_pyrp3_board)
sys.modules.setdefault("pyrp3.instrument", fake_pyrp3_instrument)

import linien_server.acquisition as acquisition_module
from linien_common.common import DECIMATION, DISPLAY_FRAME_POINTS, RAW_PSD_POINTS
from linien_server.acquisition import (
    SIGNAL_FRAC_BITS,
    SCOPE_ERROR_BUFFER_OFFSET,
    SCOPE_READ_CHUNK_POINTS,
    AcquisitionService,
    ScopeAcquisitionInterrupted,
    ScopeAcquisitionMode,
)


class FakeTriggerSource:
    none = 0
    immediately = 1
    ext_posedge = 6


@pytest.fixture(autouse=True)
def _install_trigger_source(monkeypatch):
    monkeypatch.setattr(acquisition_module, "TriggerSource", FakeTriggerSource)


class FakePerformanceStats:
    def __init__(self):
        self.durations = []

    def duration(self, name, duration):
        self.durations.append((name, duration))


class FakeScopeMemory:
    def __init__(self, words):
        self.words = np.asarray(words, dtype=np.uint32)
        self.read_calls = []

    def reads(self, address, length):
        self.read_calls.append((address, length))
        index = (address - SCOPE_ERROR_BUFFER_OFFSET) // 4
        if index < 0:
            raise AssertionError("raw/PSD must not read the amplitude BRAM")
        return self.words[index : index + length]


def make_mode_service():
    service = object.__new__(AcquisitionService)
    service.scope_mode_lock = Lock()
    service.scope_acquisition_mode = ScopeAcquisitionMode.DISPLAY
    service.scope_mode_generation = 0
    service.raw_acquisition_decimation = 0
    service.scope_acquisition_status_lock = Lock()
    service.scope_acquisition_status = {
        "state": "ready",
        "healthy": True,
        "mode": ScopeAcquisitionMode.DISPLAY.value,
    }
    service.data = b"stale"
    service.data_hash = 1.0
    service.data_was_raw = False
    return service


def test_raw_error_frame_reads_only_error_bram_and_preserves_q10_bits():
    q10 = ((np.arange(RAW_PSD_POINTS, dtype=np.int32) % 2049) - 1024).astype(
        np.int16
    )
    words = q10.astype(np.int32) & ((1 << 14) - 1)
    scope = FakeScopeMemory(words)
    service = object.__new__(AcquisitionService)
    service.red_pitaya = types.SimpleNamespace(scope=scope)

    start = RAW_PSD_POINTS - 4
    frame = service.read_scope_raw_error_frame(
        start,
        decimation=16,
        sequence=7,
        trigger_source="software_immediate",
        timestamp_utc="2026-08-18T00:00:00+00:00",
    )

    expected = np.concatenate((q10[start:], q10[:start]))
    np.testing.assert_array_equal(frame["error_signal_q10"], expected)
    assert frame["error_signal_q10"].dtype == np.int16
    assert scope.read_calls == [
        (
            SCOPE_ERROR_BUFFER_OFFSET + 4 * chunk_start,
            SCOPE_READ_CHUNK_POINTS,
        )
        for chunk_start in range(0, RAW_PSD_POINTS, SCOPE_READ_CHUNK_POINTS)
    ]
    assert frame["frame_metadata"] == {
        "frame_type": "raw_psd",
        "channel": "error_signal_q10",
        "sequence": 7,
        "point_count": RAW_PSD_POINTS,
        "decimation": 16,
        "sample_interval_s": 16 / 125_000_000,
        "trigger_source": "software_immediate",
        "timestamp_utc": "2026-08-18T00:00:00+00:00",
        "error_fractional_bits": SIGNAL_FRAC_BITS,
    }


def test_display_and_raw_psd_modes_are_explicit_and_mutually_exclusive():
    service = make_mode_service()
    calls = []
    service._acquire_scope_frame = lambda **kwargs: calls.append(kwargs) or {
        "mode": "raw" if kwargs["raw"] else "display"
    }

    display_payload, display_is_raw = service._acquire_scope_payload(Event(), Event())
    assert (display_payload, display_is_raw) == ({"mode": "display"}, False)
    assert calls[-1]["point_count"] == DISPLAY_FRAME_POINTS
    assert calls[-1]["decimation"] == DECIMATION

    service.exposed_set_raw_acquisition(True, 4)
    assert service.data is None
    assert service.data_hash is None
    raw_payload, raw_is_raw = service._acquire_scope_payload(Event(), Event())
    assert (raw_payload, raw_is_raw) == ({"mode": "raw"}, True)
    assert calls[-1]["point_count"] == RAW_PSD_POINTS
    assert calls[-1]["decimation"] == 16

    service.exposed_set_raw_acquisition(False, 4)
    restored_payload, restored_is_raw = service._acquire_scope_payload(
        Event(), Event()
    )
    assert (restored_payload, restored_is_raw) == ({"mode": "display"}, False)
    assert service.exposed_get_scope_acquisition_status()["mode"] == "display"


def test_inflight_frame_is_rejected_when_mode_changes():
    service = make_mode_service()
    service.exposed_set_raw_acquisition(True, 2)

    def acquire_then_switch(**_kwargs):
        service.exposed_set_raw_acquisition(False, 2)
        return {"stale": True}

    service._acquire_scope_frame = acquire_then_switch

    with pytest.raises(ScopeAcquisitionInterrupted, match="mode changed"):
        service._acquire_scope_payload(Event(), Event())


@pytest.mark.parametrize("bad_decimation", [-1, 32, True, 1.5])
def test_raw_mode_rejects_unrepresentable_decimation_exponents(bad_decimation):
    service = make_mode_service()
    expected_error = TypeError if isinstance(bad_decimation, (bool, float)) else ValueError
    with pytest.raises(expected_error):
        service.exposed_set_raw_acquisition(True, bad_decimation)


def test_low_speed_scalar_state_refreshes_while_waiting_for_raw_frame(monkeypatch):
    service = make_mode_service()
    trigger_values = iter([1, 0])

    class SequenceScope:
        @property
        def trigger_source(self):
            return next(trigger_values)

    scope = SequenceScope()
    service.red_pitaya = types.SimpleNamespace(scope=scope)
    service._scalar_monitor_enabled = True
    service._last_csr_monitor_read = 0.0
    service.latest_state = None
    service.latest_state_version = 0
    service.latest_state_uuid = None
    service.latest_state_lock = Lock()
    service.data_uuid = 9.0
    service.performance_stats = FakePerformanceStats()
    scalar_reads = []
    service.read_data = lambda: scalar_reads.append(1) or {"error_signal": 0.25}

    clock = iter([0.0, 0.01, 0.011, 0.012, 0.02, 0.021, 0.022])
    monkeypatch.setattr(acquisition_module, "monotonic", lambda: next(clock))
    monkeypatch.setattr(acquisition_module, "sleep", lambda _delay: None)

    service._wait_for_scope_completion(
        point_count=1,
        decimation=1,
        timeout_s=0.1,
        stop_event=Event(),
        pause_event=Event(),
    )

    assert len(scalar_reads) == 2
    assert service.latest_state == {"error_signal": 0.25}
    assert service.latest_state_version == 2


def test_stage5_source_removes_legacy_raw_tuple_semantics():
    acquisition_source = (
        PROJECT_ROOT / "linien-server" / "linien_server" / "acquisition.py"
    ).read_text(encoding="utf-8")
    noise_source = (
        PROJECT_ROOT / "linien-server" / "linien_server" / "noise_analysis.py"
    ).read_text(encoding="utf-8")

    assert "def read_data_raw(" not in acquisition_source
    assert "read_scope_raw_error_frame" in acquisition_source
    assert "SCOPE_ERROR_BUFFER_OFFSET" in acquisition_source
    assert "data[0]" not in noise_source
    assert "error_signal_q10" in noise_source
