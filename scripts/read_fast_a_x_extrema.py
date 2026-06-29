"""Record fast_a_out_i/q CSR samples to /data/testdata.

Run this on the Red Pitaya/server side after the FPGA and Linien server
environment are available. The script path is kept for the earlier fast_a_x
workflow, but the recorded values are now the demodulated and filtered I/Q
signals that feed the FPGA power calculation.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from datetime import datetime
from math import sqrt
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SERVER_SRC = PROJECT_ROOT / "linien-server"
if str(SERVER_SRC) not in sys.path:
    sys.path.insert(0, str(SERVER_SRC))

from linien_server import csrmap
from linien_server.csr import PythonCSR
from linien_server.tracking.fixed_point_utils import FixedPointConverter


POWER_FRAC_BITS = 10
FAST_ADC_WIDTH = 14
FAST_IQ_WIDTH = csrmap.csr["fast_a_out_i"][2]
FAST_IQ_SHIFT = FAST_IQ_WIDTH - FAST_ADC_WIDTH
FAST_IQ_POWER_SHIFT = ((2 * FAST_IQ_WIDTH + 1) - FAST_IQ_WIDTH) + 1
DEFAULT_OUTPUT_DIR = Path("/data/testdata")
DEFAULT_DURATION = 1.0
DEFAULT_SAMPLE_INTERVAL = 0.01


def to_signed(value: int, width: int) -> int:
    sign_bit = 1 << (width - 1)
    if value & sign_bit:
        return value - (1 << width)
    return value


def read_signed_csr(csr: PythonCSR, name: str) -> int:
    value = int(csr.get(name))
    width = csrmap.csr[name][2]
    return to_signed(value, width)


def read_power_a(csr: PythonCSR) -> tuple[int | str, float | str]:
    if "err_calc_power_signal_a_out" not in csrmap.csr:
        return "", ""

    power_a_raw = int(csr.get("err_calc_power_signal_a_out"))
    power_a = FixedPointConverter.fixed_to_unsigned_float(
        power_a_raw,
        csrmap.csr["err_calc_power_signal_a_out"][2],
        POWER_FRAC_BITS,
    )
    return power_a_raw, power_a


def make_sample_row(
    csr: PythonCSR,
    frequency_mhz: float | str,
    run_index: int,
    sample_index: int,
    start_time: float,
    duration: float,
    sample_interval: float,
) -> dict[str, float | int | str]:
    i_value = read_signed_csr(csr, "fast_a_out_i")
    q_value = read_signed_csr(csr, "fast_a_out_q")
    iq_power_full = i_value * i_value + q_value * q_value
    estimated_power_raw = iq_power_full >> FAST_IQ_POWER_SHIFT
    power_a_raw, power_a = read_power_a(csr)

    return {
        "timestamp_utc": datetime.utcnow().isoformat(timespec="microseconds"),
        "row_type": "sample",
        "frequency_mhz": frequency_mhz,
        "run_index": run_index,
        "duration_s": duration,
        "sample_interval_s": sample_interval,
        "sample_index": sample_index,
        "elapsed_s": time.monotonic() - start_time,
        "fast_a_out_i": i_value,
        "fast_a_out_q": q_value,
        "fast_a_out_i_adc_counts": i_value / (1 << FAST_IQ_SHIFT),
        "fast_a_out_q_adc_counts": q_value / (1 << FAST_IQ_SHIFT),
        "iq_power_full": iq_power_full,
        "estimated_power_raw_from_iq": estimated_power_raw,
        "estimated_power_from_iq": estimated_power_raw / (1 << POWER_FRAC_BITS),
        "power_signal_a_raw": power_a_raw,
        "power_signal_a": power_a,
        "fast_a_out_i_rms_adc_counts": "",
        "fast_a_out_q_rms_adc_counts": "",
        "iq_magnitude_rms_adc_counts": "",
    }


def average(rows: list[dict[str, float | int | str]], key: str) -> float | str:
    values = [float(row[key]) for row in rows if row.get(key) not in ("", None)]
    return sum(values) / len(values) if values else ""


def make_summary_row(
    rows: list[dict[str, float | int | str]],
    frequency_mhz: float | str,
    run_index: int,
    duration: float,
    sample_interval: float,
    elapsed_time: float,
) -> dict[str, float | int | str]:
    mean_i_square = sum(float(row["fast_a_out_i"]) ** 2 for row in rows) / len(rows)
    mean_q_square = sum(float(row["fast_a_out_q"]) ** 2 for row in rows) / len(rows)
    scale = 1 << FAST_IQ_SHIFT

    return {
        "timestamp_utc": datetime.utcnow().isoformat(timespec="microseconds"),
        "row_type": "average",
        "frequency_mhz": frequency_mhz,
        "run_index": run_index,
        "duration_s": duration,
        "sample_interval_s": sample_interval,
        "sample_index": len(rows),
        "elapsed_s": elapsed_time,
        "fast_a_out_i": average(rows, "fast_a_out_i"),
        "fast_a_out_q": average(rows, "fast_a_out_q"),
        "fast_a_out_i_adc_counts": average(rows, "fast_a_out_i_adc_counts"),
        "fast_a_out_q_adc_counts": average(rows, "fast_a_out_q_adc_counts"),
        "iq_power_full": average(rows, "iq_power_full"),
        "estimated_power_raw_from_iq": average(rows, "estimated_power_raw_from_iq"),
        "estimated_power_from_iq": average(rows, "estimated_power_from_iq"),
        "power_signal_a_raw": average(rows, "power_signal_a_raw"),
        "power_signal_a": average(rows, "power_signal_a"),
        "fast_a_out_i_rms_adc_counts": sqrt(mean_i_square) / scale,
        "fast_a_out_q_rms_adc_counts": sqrt(mean_q_square) / scale,
        "iq_magnitude_rms_adc_counts": sqrt(mean_i_square + mean_q_square) / scale,
    }


def measure_fast_a_iq(
    csr: PythonCSR,
    duration: float,
    sample_interval: float,
    frequency_mhz: float | str,
    run_index: int,
) -> list[dict[str, float | int | str]]:
    rows: list[dict[str, float | int | str]] = []
    start_time = time.monotonic()
    deadline = start_time + duration
    sample_index = 0

    while time.monotonic() < deadline:
        rows.append(
            make_sample_row(
                csr,
                frequency_mhz,
                run_index,
                sample_index,
                start_time,
                duration,
                sample_interval,
            )
        )
        sample_index += 1

        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(sample_interval, remaining))

    rows.append(
        make_summary_row(
            rows,
            frequency_mhz,
            run_index,
            duration,
            sample_interval,
            time.monotonic() - start_time,
        )
    )
    return rows


def write_rows(output_dir: Path, rows: list[dict[str, float | int | str]]) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"fast_a_iq_{datetime.utcnow():%Y%m%d_%H%M%S_%f}.csv"

    fieldnames = [
        "timestamp_utc",
        "row_type",
        "frequency_mhz",
        "run_index",
        "duration_s",
        "sample_interval_s",
        "sample_index",
        "elapsed_s",
        "fast_a_out_i",
        "fast_a_out_q",
        "fast_a_out_i_adc_counts",
        "fast_a_out_q_adc_counts",
        "iq_power_full",
        "estimated_power_raw_from_iq",
        "estimated_power_from_iq",
        "power_signal_a_raw",
        "power_signal_a",
        "fast_a_out_i_rms_adc_counts",
        "fast_a_out_q_rms_adc_counts",
        "iq_magnitude_rms_adc_counts",
    ]
    with output_path.open("w", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return output_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read fast_a_out_i/q and save I/Q plus power estimates to CSV."
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=DEFAULT_DURATION,
        help="Sampling time for each run, in seconds.",
    )
    parser.add_argument(
        "--sample-interval",
        type=float,
        default=DEFAULT_SAMPLE_INTERVAL,
        help="Delay between current CSR samples, in seconds.",
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=1,
        help="Number of repeated sampling runs to record.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.0,
        help="Delay between repeated sampling runs, in seconds.",
    )
    parser.add_argument(
        "--frequency-mhz",
        type=float,
        default=None,
        help="Optional frequency label to store with the measurement.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory where the CSV file will be written.",
    )
    return parser.parse_args()


def format_value(value: float | int | str) -> str:
    if value == "":
        return "-"
    return f"{float(value):.6f}"


def main() -> None:
    args = parse_args()
    if args.duration <= 0:
        raise ValueError("--duration must be positive")
    if args.sample_interval <= 0:
        raise ValueError("--sample-interval must be positive")
    if args.samples <= 0:
        raise ValueError("--samples must be positive")

    from pyrp3.board import RedPitaya  # type: ignore

    csr = PythonCSR(RedPitaya())
    rows: list[dict[str, float | int | str]] = []
    frequency_mhz = "" if args.frequency_mhz is None else args.frequency_mhz

    for run_index in range(args.samples):
        run_rows = measure_fast_a_iq(
            csr,
            args.duration,
            args.sample_interval,
            frequency_mhz,
            run_index,
        )
        rows.extend(run_rows)
        summary = run_rows[-1]

        print(
            "run=%d samples=%d i_rms_adc=%s q_rms_adc=%s iq_rms_adc=%s "
            "estimated_power=%s power_signal_a=%s"
            % (
                run_index + 1,
                int(summary["sample_index"]),
                format_value(summary["fast_a_out_i_rms_adc_counts"]),
                format_value(summary["fast_a_out_q_rms_adc_counts"]),
                format_value(summary["iq_magnitude_rms_adc_counts"]),
                format_value(summary["estimated_power_from_iq"]),
                format_value(summary["power_signal_a"]),
            )
        )

        if run_index + 1 < args.samples and args.interval > 0:
            time.sleep(args.interval)

    output_path = write_rows(args.output_dir, rows)
    print(f"wrote {len(rows)} row(s) to {output_path}")


if __name__ == "__main__":
    main()
