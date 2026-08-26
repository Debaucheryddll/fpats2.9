"""Export the most recently displayed Scope frames as CSV files."""

from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from linien_gui.voltage_calibration import (
    adc_restored_series_to_calibrated_vpp,
)


SCOPE_FRAME_EXPORT_COUNT = 5
SCOPE_FRAME_EXPORT_DIRECTORY_NAME = "scope_frame_exports"
CONTIGUOUS_CAPTURE_POINTS = 81920


def copy_scope_frame_for_export(frame: dict[str, Any]) -> dict[str, Any]:
    """Return an independent snapshot of one plot-ready Scope frame."""

    return {
        "time_s": np.array(frame["time_s"], dtype=np.float64, copy=True),
        "error_signal": np.array(frame["error_signal"], dtype=np.float64, copy=True),
        "amplitude_signal_a": np.array(
            frame["amplitude_signal_a"], dtype=np.float64, copy=True
        ),
        "amplitude_signal_b": np.array(
            frame["amplitude_signal_b"], dtype=np.float64, copy=True
        ),
        "frame_metadata": dict(frame.get("frame_metadata", {})),
    }


def _validate_frame(frame: dict[str, Any]) -> int:
    fields = (
        "time_s",
        "error_signal",
        "amplitude_signal_a",
        "amplitude_signal_b",
    )
    arrays = [np.asarray(frame[field]) for field in fields]
    if any(values.ndim != 1 for values in arrays):
        raise ValueError("Scope export fields must be one-dimensional")
    point_count = len(arrays[0])
    if point_count == 0 or any(len(values) != point_count for values in arrays[1:]):
        raise ValueError("Scope export fields must have the same non-zero length")
    if any(not np.all(np.isfinite(values)) for values in arrays):
        raise ValueError("Scope export fields must contain only finite values")
    return point_count


def _metadata_header(metadata: dict[str, Any]) -> str:
    lines = []
    for key in (
        "sequence",
        "timestamp_utc",
        "point_count",
        "decimation",
        "sample_interval_s",
        "trigger_source",
        "error_fractional_bits",
        "amplitude_storage_shift",
        "capture_duration_s",
        "continuity_verified",
        "samples_accepted",
        "samples_written",
        "fifo_overflow",
        "axi_error",
    ):
        if key in metadata:
            lines.append(f"{key}: {metadata[key]}")
    lines.append(
        "sample_index,time_s,amplitude_a_counts,amplitude_a_vpp,"
        "amplitude_b_counts,amplitude_b_vpp,error_signal,error_signal_q10"
    )
    return "\n".join(lines)


def export_scope_frames(
    frames: Iterable[dict[str, Any]],
    output_directory: Path,
    *,
    timestamp: datetime | None = None,
) -> list[Path]:
    """Write exactly five chronological Scope frames to numbered CSV files.

    File number 1 is the oldest displayed frame and file number 5 is the newest.
    The decimal error signal and its exact Q10 integer representation are both
    retained. Amplitude A/B are exported in restored FPGA counts and calibrated
    Vpp so the files do not depend on the GUI's current amplitude-unit setting.
    """

    snapshots = [copy_scope_frame_for_export(frame) for frame in frames]
    if len(snapshots) != SCOPE_FRAME_EXPORT_COUNT:
        raise ValueError(
            f"Exactly {SCOPE_FRAME_EXPORT_COUNT} Scope frames are required; "
            f"received {len(snapshots)}"
        )

    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    timestamp = timestamp or datetime.now()
    group_name = timestamp.strftime("scope_frames_%Y%m%d_%H%M%S_%f")

    output_paths: list[Path] = []
    temporary_paths: list[Path] = []
    try:
        for frame_number, frame in enumerate(snapshots, start=1):
            point_count = _validate_frame(frame)
            time_s = frame["time_s"]
            amplitude_a = frame["amplitude_signal_a"]
            amplitude_b = frame["amplitude_signal_b"]
            error_signal = frame["error_signal"]
            error_q10 = np.rint(error_signal * (1 << 10)).astype(np.int64)
            values = np.column_stack(
                (
                    np.arange(point_count, dtype=np.int64),
                    time_s,
                    amplitude_a,
                    adc_restored_series_to_calibrated_vpp(amplitude_a, "A"),
                    amplitude_b,
                    adc_restored_series_to_calibrated_vpp(amplitude_b, "B"),
                    error_signal,
                    error_q10,
                )
            )

            output_path = output_directory / f"{group_name}_{frame_number}.csv"
            temporary_path = output_path.with_suffix(".csv.tmp")
            output_paths.append(output_path)
            temporary_paths.append(temporary_path)
            np.savetxt(
                temporary_path,
                values,
                delimiter=",",
                fmt=("%d", "%.12e", "%.12g", "%.12e", "%.12g", "%.12e", "%.12g", "%d"),
                header=_metadata_header(frame["frame_metadata"]),
                comments="# ",
            )
            temporary_path.replace(output_path)
    except Exception:
        for path in temporary_paths + output_paths:
            path.unlink(missing_ok=True)
        raise

    return output_paths


def export_contiguous_scope_capture(
    frame: dict[str, Any],
    output_directory: Path,
    *,
    timestamp: datetime | None = None,
) -> Path:
    """Write one hardware-contiguous 81920-point capture to one CSV."""

    metadata = dict(frame.get("frame_metadata", {}))
    if metadata.get("frame_type") != "contiguous_capture":
        raise ValueError("payload is not a contiguous Scope capture")
    if metadata.get("continuity_verified") is not True:
        raise ValueError("hardware continuity checks did not pass")

    sample_interval_s = float(metadata["sample_interval_s"])
    error_fractional_bits = int(metadata.get("error_fractional_bits", 10))
    amplitude_a = np.asarray(frame["amplitude_signal_a"], dtype=np.float64)
    amplitude_b = np.asarray(frame["amplitude_signal_b"], dtype=np.float64)
    error_q = np.asarray(frame["error_signal"], dtype=np.int16)
    auxiliary = np.asarray(frame["auxiliary_signal"], dtype=np.int16)
    lengths = {len(amplitude_a), len(amplitude_b), len(error_q), len(auxiliary)}
    if lengths != {CONTIGUOUS_CAPTURE_POINTS}:
        raise ValueError(
            "contiguous capture channels must each contain exactly "
            f"{CONTIGUOUS_CAPTURE_POINTS} points"
        )

    time_s = np.arange(CONTIGUOUS_CAPTURE_POINTS, dtype=np.float64) * (
        sample_interval_s
    )
    values = np.column_stack(
        (
            np.arange(CONTIGUOUS_CAPTURE_POINTS, dtype=np.int64),
            time_s,
            amplitude_a,
            adc_restored_series_to_calibrated_vpp(amplitude_a, "A"),
            amplitude_b,
            adc_restored_series_to_calibrated_vpp(amplitude_b, "B"),
            error_q.astype(np.float64) / (1 << error_fractional_bits),
            error_q,
            auxiliary,
        )
    )

    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    timestamp = timestamp or datetime.now()
    output_path = output_directory / timestamp.strftime(
        "scope_contiguous_81920_%Y%m%d_%H%M%S_%f.csv"
    )
    temporary_path = output_path.with_suffix(".csv.tmp")
    header = _metadata_header(metadata).replace(
        "sample_index,time_s,amplitude_a_counts,amplitude_a_vpp,"
        "amplitude_b_counts,amplitude_b_vpp,error_signal,error_signal_q10",
        "sample_index,time_s,amplitude_a_counts,amplitude_a_vpp,"
        "amplitude_b_counts,amplitude_b_vpp,error_signal,error_signal_q10,"
        "auxiliary_signal_raw",
    )
    try:
        np.savetxt(
            temporary_path,
            values,
            delimiter=",",
            fmt=(
                "%d",
                "%.12e",
                "%.12g",
                "%.12e",
                "%.12g",
                "%.12e",
                "%.12g",
                "%d",
                "%d",
            ),
            header=header,
            comments="# ",
        )
        temporary_path.replace(output_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        output_path.unlink(missing_ok=True)
        raise
    return output_path
