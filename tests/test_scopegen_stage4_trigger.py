"""Stage 4 tests for software-triggered continuous Scope acquisition."""

import pickle
import sys
import types
from pathlib import Path
from threading import Event, Lock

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
from linien_common.common import (
    DECIMATION,
    DISPLAY_FRAME_POINTS,
    RAW_PSD_POINTS,
)
from linien_server.acquisition import (
    SCOPE_TRIGGER_MAX_ATTEMPTS,
    AcquisitionService,
    ScopeAcquisitionError,
    ScopeAcquisitionInterrupted,
    ScopeAcquisitionMode,
    ScopeAcquisitionTimeout,
    _scope_capture_duration_s,
    _scope_capture_timeout_s,
)


class FakeTriggerSource:
    none = 0
    immediately = 1
    ext_posedge = 6


@pytest.fixture(autouse=True)
def _install_trigger_source(monkeypatch):
    monkeypatch.setattr(acquisition_module, "TriggerSource", FakeTriggerSource)


class FakeScope:
    def __init__(self):
        self.reset_calls = []
        self.arm_calls = []
        self.trigger_source_sets = []
        self.trigger_source_reads = []
        self._trigger_source = FakeTriggerSource.none
        self.data_decimation = None
        self.trigger_delay = None
        self.average = None
        self.write_pointer_trigger = 23

    def reset_writestate_machine(self, v=True):
        self.reset_calls.append(v)

    def arm_trigger(self, v=True):
        self.arm_calls.append(v)

    @property
    def trigger_source(self):
        if self.trigger_source_reads:
            return self.trigger_source_reads.pop(0)
        return self._trigger_source

    @trigger_source.setter
    def trigger_source(self, value):
        self._trigger_source = int(value)
        self.trigger_source_sets.append(int(value))


class FakePerformanceStats:
    def count(self, _name):
        pass

    def duration(self, _name, _duration):
        pass

    def flush_if_due(self):
        pass


def _make_service(scope=None):
    service = object.__new__(AcquisitionService)
    service.red_pitaya = types.SimpleNamespace(scope=scope or FakeScope())
    service.scope_acquisition_status_lock = Lock()
    service.scope_acquisition_status = {
        "state": "starting",
        "healthy": True,
        "consecutive_failures": 0,
        "last_error": None,
    }
    service.scope_frame_sequence = 0
    service.scope_mode_lock = Lock()
    service.scope_acquisition_mode = ScopeAcquisitionMode.DISPLAY
    service.scope_mode_generation = 0
    service.raw_acquisition_decimation = 0
    service.data = None
    service.data_hash = None
    service.data_was_raw = False
    return service


def test_program_scope_uses_manual_trigger_without_pyrp3_rearm_override():
    service = _make_service()
    scope = service.red_pitaya.scope

    service.program_acquisition_and_rearm(
        point_count=DISPLAY_FRAME_POINTS,
        decimation=DECIMATION,
    )

    assert scope.reset_calls == [True, False]
    assert scope.arm_calls == [False, True]
    assert scope.trigger_source_sets == [
        FakeTriggerSource.none,
        FakeTriggerSource.immediately,
    ]
    assert scope.data_decimation == DECIMATION
    assert scope.trigger_delay == DISPLAY_FRAME_POINTS - 1
    assert scope.average is True


def test_wait_for_scope_completion_observes_trigger_return_to_none(monkeypatch):
    service = _make_service()
    service.red_pitaya.scope.trigger_source_reads = [1, 1, 0]
    clock_values = iter([0.0, 0.001, 0.002, 0.003])
    monkeypatch.setattr(acquisition_module, "monotonic", lambda: next(clock_values))
    monkeypatch.setattr(acquisition_module, "sleep", lambda _delay: None)

    service._wait_for_scope_completion(
        point_count=1,
        decimation=1,
        timeout_s=0.1,
        stop_event=Event(),
        pause_event=Event(),
    )

    assert service.red_pitaya.scope.trigger_source_reads == []


def test_wait_for_scope_completion_is_interruptible_by_pause():
    service = _make_service()
    pause_event = Event()
    pause_event.set()

    with pytest.raises(ScopeAcquisitionInterrupted, match="pause or shutdown"):
        service._wait_for_scope_completion(
            point_count=DISPLAY_FRAME_POINTS,
            decimation=DECIMATION,
            timeout_s=1.0,
            stop_event=Event(),
            pause_event=pause_event,
        )


def test_capture_timeout_scales_for_slow_multi_second_frames():
    duration = _scope_capture_duration_s(DISPLAY_FRAME_POINTS, 1 << 19)
    timeout = _scope_capture_timeout_s(DISPLAY_FRAME_POINTS, 1 << 19)

    assert duration == pytest.approx(68.719476736)
    assert timeout > 2 * duration


def test_timeout_retries_then_returns_a_complete_display_frame(monkeypatch):
    service = _make_service()
    wait_calls = []

    def wait_once_then_complete(**_kwargs):
        wait_calls.append(1)
        if len(wait_calls) == 1:
            raise ScopeAcquisitionTimeout("first attempt timed out")

    monkeypatch.setattr(service, "_wait_for_scope_completion", wait_once_then_complete)
    monkeypatch.setattr(
        service,
        "read_scope_display_frame",
        lambda pointer, **kwargs: {
            "pointer": pointer,
            "sequence": kwargs["sequence"],
        },
    )

    frame = service._acquire_scope_frame(
        point_count=DISPLAY_FRAME_POINTS,
        decimation=DECIMATION,
        raw=False,
        stop_event=Event(),
        pause_event=Event(),
        timeout_s=0.01,
    )

    assert frame == {"pointer": 23, "sequence": 0}
    assert len(wait_calls) == 2
    assert service.scope_frame_sequence == 1
    assert service.scope_acquisition_status["state"] == "ready"
    assert service.scope_acquisition_status["attempt"] == 2
    assert service.scope_acquisition_status["consecutive_failures"] == 0


def test_three_timeouts_publish_error_status_and_raise(monkeypatch):
    service = _make_service()
    program_calls = []

    monkeypatch.setattr(
        service,
        "program_acquisition_and_rearm",
        lambda point_count, decimation: program_calls.append(
            (point_count, decimation)
        ),
    )
    monkeypatch.setattr(
        service,
        "_wait_for_scope_completion",
        lambda **_kwargs: (_ for _ in ()).throw(
            ScopeAcquisitionTimeout("still waiting")
        ),
    )

    with pytest.raises(ScopeAcquisitionError, match="failed after 3 attempts"):
        service._acquire_scope_frame(
            point_count=DISPLAY_FRAME_POINTS,
            decimation=DECIMATION,
            raw=False,
            stop_event=Event(),
            pause_event=Event(),
            timeout_s=0.01,
        )

    assert len(program_calls) == SCOPE_TRIGGER_MAX_ATTEMPTS
    assert service.scope_acquisition_status["state"] == "error"
    assert service.scope_acquisition_status["healthy"] is False
    assert service.scope_acquisition_status["consecutive_failures"] == 3
    assert service.exposed_get_scope_acquisition_status()["last_error"] == (
        "still waiting"
    )


def test_normal_and_raw_modes_both_request_software_triggered_frames(monkeypatch):
    service = _make_service()
    calls = []
    monkeypatch.setattr(
        service,
        "_acquire_scope_frame",
        lambda **kwargs: calls.append(kwargs) or "payload",
    )

    payload, is_raw = service._acquire_scope_payload(Event(), Event())
    assert (payload, is_raw) == ("payload", False)
    assert calls[-1]["point_count"] == DISPLAY_FRAME_POINTS
    assert calls[-1]["decimation"] == DECIMATION
    assert calls[-1]["raw"] is False

    service.exposed_set_raw_acquisition(True, 4)
    payload, is_raw = service._acquire_scope_payload(Event(), Event())
    assert (payload, is_raw) == ("payload", True)
    assert calls[-1]["point_count"] == RAW_PSD_POINTS
    assert calls[-1]["decimation"] == 16
    assert calls[-1]["raw"] is True


def test_acquisition_loop_survives_a_failed_frame_and_publishes_the_next(
    monkeypatch,
):
    service = _make_service()
    stop_event = Event()
    pause_event = Event()
    skip_event = Event()
    attempts = []

    def acquire(_stop_event, _pause_event):
        attempts.append(1)
        if len(attempts) == 1:
            raise ScopeAcquisitionError("simulated exhausted retries")
        stop_event.set()
        return {"frame": 2}, False

    service._acquire_scope_payload = acquire
    service.csr_queue = []
    service.csr_iir_queue = []
    service.slow_data_dirty = False
    service.performance_stats = FakePerformanceStats()
    service.data = None
    service.data_hash = None
    service.data_was_raw = False
    service.data_uuid = 1.0
    service.latest_state = None
    service.latest_state_version = 0
    service.latest_state_uuid = None
    service.latest_state_lock = Lock()
    service.read_data = lambda: {"error_signal": 0}
    service._scalar_monitor_enabled = True
    service._last_csr_monitor_read = 0.0
    monkeypatch.setattr(acquisition_module, "SCOPE_FAILURE_BACKOFF_S", 0.0)

    service._acquisition_loop(stop_event, pause_event, skip_event)

    assert len(attempts) == 2
    assert pickle.loads(service.data) == {"frame": 2}
    assert service.data_was_raw is False
    assert service.data_hash is not None
    assert service.latest_state == {"error_signal": 0}


def test_stage4_source_has_no_external_trigger_wait_dependency():
    acquisition_source = (
        PROJECT_ROOT / "linien-server" / "linien_server" / "acquisition.py"
    ).read_text(encoding="utf-8")
    registers_source = (
        PROJECT_ROOT / "linien-server" / "linien_server" / "registers.py"
    ).read_text(encoding="utf-8")
    server_source = (
        PROJECT_ROOT / "linien-server" / "linien_server" / "server.py"
    ).read_text(encoding="utf-8")
    communication_source = (
        PROJECT_ROOT / "linien-common" / "linien_common" / "communication.py"
    ).read_text(encoding="utf-8")

    assert "TriggerSource.immediately" in acquisition_source
    assert "TriggerSource.ext_posedge" not in acquisition_source
    assert ".scope.rearm(" not in acquisition_source
    assert "scopegen_external_trigger=0" in registers_source
    assert "exposed_get_scope_acquisition_status" in server_source
    assert "exposed_get_scope_acquisition_status" in communication_source
