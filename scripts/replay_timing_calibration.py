"""Replay a recorded error curve through the TPFC timing calibration.

The script is an offline-only stage-one validation tool.  It reads the
processed A/B error-curve CSV, recenters the delay axis at the central
error-signal zero crossing, applies the versioned calibration, and writes an
auditable CSV plus a compact JSON report.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CALIBRATION_MODULE_PATH = (
    PROJECT_ROOT
    / "linien-server"
    / "linien_server"
    / "tracking"
    / "timing_calibration.py"
)


def load_timing_calibration_class():
    """Load the calibration without importing the server package."""

    module_name = "_linien_offline_timing_calibration"
    spec = importlib.util.spec_from_file_location(
        module_name,
        CALIBRATION_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(
            f"cannot load calibration module: {CALIBRATION_MODULE_PATH}"
        )
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module.TimingCalibration


TimingCalibration = load_timing_calibration_class()


DEFAULT_INPUT = (
    PROJECT_ROOT
    / "outputs"
    / "amplitude_ab_error_curve_20260703_082433.csv"
)
DEFAULT_OUTPUT_DIR = (
    PROJECT_ROOT / "outputs" / "timing_calibration_replay_20260703_082433"
)

SMOOTHED_ACCEPTANCE = {
    "minimum_valid_fraction": 0.98,
    "maximum_rmse_fs": 0.2,
    "maximum_p95_abs_fs": 0.3,
    "maximum_abs_fs": 0.6,
}


def read_error_curve(path: Path) -> dict[str, np.ndarray]:
    """Read only the columns required by the replay."""

    required = (
        "relative_delay_ps",
        "error_smoothed",
        "error_raw",
    )
    columns: dict[str, list[float]] = {name: [] for name in required}

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [name for name in required if name not in reader.fieldnames]
        if missing:
            raise ValueError(f"missing required CSV columns: {missing}")

        for row_number, row in enumerate(reader, start=2):
            try:
                for name in required:
                    columns[name].append(float(row[name]))
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"invalid numeric value at CSV row {row_number}"
                ) from exc

    if len(columns[required[0]]) < 2:
        raise ValueError("error curve must contain at least two samples")

    return {
        name: np.asarray(values, dtype=float)
        for name, values in columns.items()
    }


def central_zero_crossing(
    delay_ps: np.ndarray,
    error: np.ndarray,
) -> float:
    """Return the linearly interpolated zero crossing nearest delay zero."""

    if delay_ps.shape != error.shape:
        raise ValueError("delay and error arrays must have the same shape")
    if delay_ps.ndim != 1 or delay_ps.size < 2:
        raise ValueError("delay and error must be one-dimensional")
    if not np.all(np.diff(delay_ps) > 0):
        raise ValueError("delay axis must be strictly increasing")
    if not np.all(np.isfinite(delay_ps)) or not np.all(np.isfinite(error)):
        raise ValueError("delay and error arrays must be finite")

    crossings: list[float] = []
    for index in range(error.size - 1):
        left_error = error[index]
        right_error = error[index + 1]
        if left_error == 0:
            crossings.append(float(delay_ps[index]))
            continue
        if left_error * right_error < 0:
            left_delay = delay_ps[index]
            right_delay = delay_ps[index + 1]
            crossing = left_delay - left_error * (
                right_delay - left_delay
            ) / (right_error - left_error)
            crossings.append(float(crossing))

    if error[-1] == 0:
        crossings.append(float(delay_ps[-1]))
    if not crossings:
        raise ValueError("no error-signal zero crossing was found")
    return min(crossings, key=abs)


def residual_metrics(
    reference_fs: np.ndarray,
    estimate_fs: np.ndarray,
    valid: np.ndarray,
) -> dict[str, float | int]:
    """Summarize timing residuals for valid calibration samples."""

    if not (
        reference_fs.shape == estimate_fs.shape == valid.shape
    ):
        raise ValueError("reference, estimate, and valid arrays must align")

    residual = estimate_fs[valid] - reference_fs[valid]
    if residual.size == 0:
        return {
            "sample_count": int(reference_fs.size),
            "valid_count": 0,
            "valid_fraction": 0.0,
            "mean_fs": float("nan"),
            "rmse_fs": float("nan"),
            "median_abs_fs": float("nan"),
            "p95_abs_fs": float("nan"),
            "max_abs_fs": float("nan"),
        }

    absolute = np.abs(residual)
    return {
        "sample_count": int(reference_fs.size),
        "valid_count": int(residual.size),
        "valid_fraction": float(residual.size / reference_fs.size),
        "mean_fs": float(np.mean(residual)),
        "rmse_fs": float(np.sqrt(np.mean(residual**2))),
        "median_abs_fs": float(np.median(absolute)),
        "p95_abs_fs": float(np.quantile(absolute, 0.95)),
        "max_abs_fs": float(np.max(absolute)),
    }


def acceptance_passed(metrics: dict[str, float | int]) -> bool:
    """Check the stage-one smoothed-curve acceptance thresholds."""

    return bool(
        metrics["valid_fraction"]
        >= SMOOTHED_ACCEPTANCE["minimum_valid_fraction"]
        and metrics["rmse_fs"]
        <= SMOOTHED_ACCEPTANCE["maximum_rmse_fs"]
        and metrics["p95_abs_fs"]
        <= SMOOTHED_ACCEPTANCE["maximum_p95_abs_fs"]
        and metrics["max_abs_fs"]
        <= SMOOTHED_ACCEPTANCE["maximum_abs_fs"]
    )


def replay(
    input_path: Path,
    output_dir: Path,
) -> tuple[Path, Path, dict[str, object]]:
    """Run one replay and write its detailed CSV and JSON report."""

    data = read_error_curve(input_path)
    calibration = TimingCalibration()
    zero_ps = central_zero_crossing(
        data["relative_delay_ps"],
        data["error_smoothed"],
    )
    time_offset_fs = (
        data["relative_delay_ps"] - zero_ps
    ) * 1_000.0
    limit = calibration.profile.time_limit_fs
    selected = (
        (time_offset_fs >= -limit)
        & (time_offset_fs <= limit)
    )

    selected_delay_ps = data["relative_delay_ps"][selected]
    selected_time_fs = time_offset_fs[selected]
    selected_smoothed = data["error_smoothed"][selected]
    selected_raw = data["error_raw"][selected]

    smoothed_time_fs, smoothed_valid = calibration.calibrate_many(
        selected_smoothed
    )
    raw_time_fs, raw_valid = calibration.calibrate_many(selected_raw)
    smoothed_metrics = residual_metrics(
        selected_time_fs,
        smoothed_time_fs,
        smoothed_valid,
    )
    raw_metrics = residual_metrics(
        selected_time_fs,
        raw_time_fs,
        raw_valid,
    )
    passed = acceptance_passed(smoothed_metrics)

    output_dir.mkdir(parents=True, exist_ok=True)
    replay_csv = output_dir / "timing_calibration_replay.csv"
    report_json = output_dir / "timing_calibration_report.json"

    with replay_csv.open("w", encoding="utf-8", newline="") as handle:
        fieldnames = (
            "relative_delay_ps",
            "reference_time_offset_fs",
            "error_smoothed",
            "estimated_time_smoothed_fs",
            "residual_smoothed_fs",
            "smoothed_valid",
            "error_raw",
            "estimated_time_raw_fs",
            "residual_raw_fs",
            "raw_valid",
        )
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for index in range(selected_time_fs.size):
            smoothed_estimate = smoothed_time_fs[index]
            raw_estimate = raw_time_fs[index]
            writer.writerow(
                {
                    "relative_delay_ps": selected_delay_ps[index],
                    "reference_time_offset_fs": selected_time_fs[index],
                    "error_smoothed": selected_smoothed[index],
                    "estimated_time_smoothed_fs": smoothed_estimate,
                    "residual_smoothed_fs": (
                        smoothed_estimate - selected_time_fs[index]
                    ),
                    "smoothed_valid": int(smoothed_valid[index]),
                    "error_raw": selected_raw[index],
                    "estimated_time_raw_fs": raw_estimate,
                    "residual_raw_fs": (
                        raw_estimate - selected_time_fs[index]
                    ),
                    "raw_valid": int(raw_valid[index]),
                }
            )

    report: dict[str, object] = {
        "input_path": str(input_path.resolve()),
        "profile": asdict(calibration.profile),
        "central_zero_crossing_ps": zero_ps,
        "valid_error_range": {
            "minimum": calibration.min_error,
            "maximum": calibration.max_error,
        },
        "zero_slope": {
            "per_fs": calibration.zero_slope_per_fs,
            "per_ps": calibration.zero_slope_per_ps,
            "inverse_fs_per_error": 1.0
            / calibration.zero_slope_per_fs,
        },
        "smoothed_metrics": smoothed_metrics,
        "raw_metrics": raw_metrics,
        "acceptance_thresholds": SMOOTHED_ACCEPTANCE,
        "acceptance_passed": passed,
    }
    with report_json.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    return replay_csv, report_json, report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help="processed A/B error-curve CSV",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="directory for replay CSV and JSON report",
    )
    parser.add_argument(
        "--require-pass",
        action="store_true",
        help="exit non-zero when smoothed replay acceptance fails",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    replay_csv, report_json, report = replay(
        args.input,
        args.output_dir,
    )
    smoothed = report["smoothed_metrics"]
    raw = report["raw_metrics"]
    print(f"Calibration: {report['profile']['calibration_id']}")
    print(
        "Smoothed replay: "
        f"RMSE={smoothed['rmse_fs']:.6f} fs, "
        f"P95={smoothed['p95_abs_fs']:.6f} fs, "
        f"max={smoothed['max_abs_fs']:.6f} fs"
    )
    print(
        "Raw replay: "
        f"RMSE={raw['rmse_fs']:.6f} fs, "
        f"P95={raw['p95_abs_fs']:.6f} fs"
    )
    print(f"Acceptance passed: {report['acceptance_passed']}")
    print(f"Replay CSV: {replay_csv}")
    print(f"Report JSON: {report_json}")

    if args.require_pass and not report["acceptance_passed"]:
        return 1
    if not all(
        math.isfinite(float(smoothed[name]))
        for name in ("rmse_fs", "p95_abs_fs", "max_abs_fs")
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
