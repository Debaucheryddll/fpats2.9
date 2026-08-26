"""Stage 5 tests for semantic Q10 raw frames consumed by PSD analysis."""

import pickle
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

fake_pylpsd = types.ModuleType("pylpsd")
fake_pylpsd.lpsd = lambda *_args, **_kwargs: (
    np.array([1.0]),
    np.array([1.0]),
)
sys.modules.setdefault("pylpsd", fake_pylpsd)

from linien_common.common import (
    ERROR_SIGNAL_Q10_FRACTIONAL_BITS,
    PSDAlgorithm,
    RAW_PSD_POINTS,
)
import linien_server.noise_analysis as noise_module
from linien_server.noise_analysis import PSDAcquisition, decode_raw_error_frame
from linien_server.parameters import Parameters


def make_raw_frame(decimation_exponent=0):
    values = np.zeros(RAW_PSD_POINTS, dtype=np.int16)
    values[:6] = [-1024, -1, 0, 1, 341, 1024]
    decimation = 1 << decimation_exponent
    return {
        "error_signal_q10": values,
        "frame_metadata": {
            "frame_type": "raw_psd",
            "channel": "error_signal_q10",
            "sequence": 3,
            "point_count": RAW_PSD_POINTS,
            "decimation": decimation,
            "sample_interval_s": decimation / 125_000_000,
            "trigger_source": "software_immediate",
            "timestamp_utc": "2026-08-18T00:00:00+00:00",
            "error_fractional_bits": ERROR_SIGNAL_Q10_FRACTIONAL_BITS,
        },
    }


class FakeParameter:
    def __init__(self, value=None):
        self.value = value
        self.callbacks = []

    def add_callback(self, callback, call_immediately=True):
        self.callbacks.append(callback)
        if call_immediately:
            callback(self.value)

    def remove_callback(self, callback):
        self.callbacks.remove(callback)


class FakeControl:
    def __init__(self):
        self.calls = []

    def exposed_pause_acquisition(self):
        self.calls.append("pause")

    def exposed_write_registers(self):
        self.calls.append("write")

    def exposed_continue_acquisition(self):
        self.calls.append("continue")


def make_parameters(max_decimation=0):
    return types.SimpleNamespace(
        task=FakeParameter(None),
        psd_acquisition_running=FakeParameter(False),
        acquisition_raw_data=FakeParameter(None),
        acquisition_raw_enabled=FakeParameter(False),
        acquisition_raw_decimation=FakeParameter(1),
        acquisition_raw_filter_enabled=FakeParameter(False),
        acquisition_raw_filter_frequency=FakeParameter(0),
        pause_acquisition=FakeParameter(False),
        psd_algorithm=FakeParameter(PSDAlgorithm.WELCH),
        psd_acquisition_max_decimation=FakeParameter(max_decimation),
        psd_data_partial=FakeParameter(None),
        psd_data_complete=FakeParameter(None),
        p=FakeParameter(1),
        i=FakeParameter(2),
        d=FakeParameter(3),
    )


def test_decode_raw_error_frame_restores_q10_fractional_values_exactly():
    signal, metadata = decode_raw_error_frame(make_raw_frame())

    np.testing.assert_array_equal(
        signal[:6],
        np.array([-1.0, -1 / 1024, 0.0, 1 / 1024, 341 / 1024, 1.0]),
    )
    assert signal.dtype == np.float64
    assert len(signal) == RAW_PSD_POINTS
    assert metadata["channel"] == "error_signal_q10"


def test_parameters_keep_generic_psd_task_handle_after_autolock_removal():
    parameters = Parameters()

    assert parameters.task.value is None
    assert parameters.task.can_be_cached is False
    assert parameters.psd_acquisition_max_decimation.max == 31


@pytest.mark.parametrize(
    "frame, error",
    [
        ((np.zeros(1),), TypeError),
        ({"error_signal_q10": np.zeros(RAW_PSD_POINTS)}, ValueError),
        (
            {
                **make_raw_frame(),
                "frame_metadata": {
                    **make_raw_frame()["frame_metadata"],
                    "channel": "amplitude_a",
                },
            },
            ValueError,
        ),
    ],
)
def test_decode_raw_error_frame_rejects_legacy_or_wrong_channel_payloads(
    frame, error
):
    with pytest.raises(error):
        decode_raw_error_frame(frame)


def test_psd_uses_decimal_error_signal_and_restores_display_mode(monkeypatch):
    parameters = make_parameters(max_decimation=0)
    control = FakeControl()
    captured = {}

    monkeypatch.setattr(noise_module, "sleep", lambda _delay: None)

    def fake_residual(dt, sig, algorithm):
        captured["dt"] = dt
        captured["signal"] = np.asarray(sig).copy()
        captured["algorithm"] = algorithm
        return np.array([1.0]), np.array([2.0])

    monkeypatch.setattr(noise_module, "residual_freq_noise", fake_residual)

    task = PSDAcquisition(control, parameters)
    parameters.task.value = task
    task.run()
    task.react_to_new_signal(pickle.dumps(make_raw_frame(0)))

    assert captured["dt"] == pytest.approx(1 / 125_000_000)
    assert captured["signal"][1] == pytest.approx(-1 / 1024)
    assert parameters.acquisition_raw_enabled.value is False
    assert parameters.acquisition_raw_filter_enabled.value is False
    assert parameters.psd_acquisition_running.value is False
    assert parameters.task.value is None
    assert control.calls == [
        "pause",
        "write",
        "continue",
        "pause",
        "write",
        "continue",
    ]
    assert task.recorded_signals_by_decimation[0][4] == pytest.approx(341 / 1024)


def test_bad_psd_frame_is_contained_and_normal_mode_is_restored(monkeypatch):
    parameters = make_parameters(max_decimation=18)
    control = FakeControl()
    monkeypatch.setattr(noise_module, "sleep", lambda _delay: None)
    task = PSDAcquisition(control, parameters)
    parameters.task.value = task
    task.run()

    # The callback must contain the format error instead of killing the server
    # data-pusher thread that assigned acquisition_raw_data.
    task.react_to_new_signal(pickle.dumps((np.zeros(4), np.zeros(4))))

    assert task.running is False
    assert parameters.acquisition_raw_enabled.value is False
    assert parameters.psd_acquisition_running.value is False
    assert parameters.task.value is None
    assert control.calls[-3:] == ["pause", "write", "continue"]
