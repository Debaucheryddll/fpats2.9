"""Capture and summarize Stage 7 semantic Scope frames from a Red Pitaya."""

import argparse
import csv
import json
import pickle
import sys
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path
from statistics import mean
from time import monotonic, sleep

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
for package_directory in (
    "linien-common",
    "linien-client",
    "linien-gui",
):
    sys.path.insert(0, str(PROJECT_ROOT / package_directory))

from linien_client.connection import LinienClient
from linien_client.device import Device
from linien_gui.scope_frame import prepare_scope_display_frame


def decode_display_frame(payload: object) -> tuple[dict, int | None]:
    payload_bytes = None
    if isinstance(payload, (bytes, bytearray, memoryview)):
        payload_bytes = len(payload)
        payload = pickle.loads(payload)
    if not isinstance(payload, dict):
        raise TypeError("to_plot does not contain a dictionary")
    prepare_scope_display_frame(payload)
    return payload, payload_bytes


def percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    return float(np.percentile(np.asarray(values), quantile))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=18862)
    parser.add_argument("--username", default="root")
    parser.add_argument(
        "--password",
        help="Omit this option to enter the password without echoing it.",
    )
    parser.add_argument("--duration", type=float, default=60.0)
    parser.add_argument("--poll-interval", type=float, default=0.01)
    parser.add_argument("--max-saved-frames", type=int, default=50)
    parser.add_argument("--autostart-server", action="store_true")
    parser.add_argument("--output-dir", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.duration <= 0 or args.poll_interval <= 0:
        raise ValueError("duration and poll interval must be positive")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = args.output_dir or (
        PROJECT_ROOT / "outputs" / f"scopegen_stage7_board_{timestamp}"
    )
    output_dir = output_dir.resolve()
    frames_dir = output_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    password = args.password if args.password is not None else getpass("Password: ")
    device = Device(
        host=args.host,
        port=args.port,
        username=args.username,
        password=password,
    )
    client = LinienClient(device)

    rows: list[dict] = []
    arrival_intervals: list[float] = []
    sequence_gaps = 0
    invalid_payloads = 0
    last_sequence = None
    last_arrival = None
    last_status = None

    try:
        client.connect(
            autostart_server=args.autostart_server,
            use_parameter_cache=False,
        )
        started = monotonic()
        while monotonic() - started < args.duration:
            payload = client.parameters.to_plot.value
            try:
                frame, payload_bytes = decode_display_frame(payload)
            except (TypeError, ValueError, pickle.PickleError):
                invalid_payloads += 1
                sleep(args.poll_interval)
                continue

            metadata = frame["frame_metadata"]
            sequence = int(metadata["sequence"])
            if sequence == last_sequence:
                sleep(args.poll_interval)
                continue

            arrived = monotonic()
            if last_arrival is not None:
                arrival_intervals.append(arrived - last_arrival)
            if last_sequence is not None and sequence > last_sequence:
                sequence_gaps += max(0, sequence - last_sequence - 1)
            last_arrival = arrived
            last_sequence = sequence

            error_q10 = np.asarray(frame["error_signal"], dtype=np.int16)
            amplitude_a = np.asarray(frame["amplitude_signal_a"], dtype=np.float64)
            amplitude_b = np.asarray(frame["amplitude_signal_b"], dtype=np.float64)
            auxiliary = np.asarray(frame["auxiliary_signal"], dtype=np.int16)
            nonzero_error = np.abs(error_q10[error_q10 != 0])

            last_status = dict(client.control.exposed_get_scope_acquisition_status())
            rows.append(
                {
                    "sequence": sequence,
                    "received_utc": datetime.now(timezone.utc).isoformat(),
                    "point_count": int(metadata["point_count"]),
                    "decimation": int(metadata["decimation"]),
                    "sample_interval_s": float(metadata["sample_interval_s"]),
                    "payload_bytes": payload_bytes,
                    "error_q10_min": int(np.min(error_q10)),
                    "error_q10_max": int(np.max(error_q10)),
                    "error_q10_smallest_nonzero_abs": (
                        int(np.min(nonzero_error)) if nonzero_error.size else None
                    ),
                    "amplitude_a_min": float(np.min(amplitude_a)),
                    "amplitude_a_max": float(np.max(amplitude_a)),
                    "amplitude_b_min": float(np.min(amplitude_b)),
                    "amplitude_b_max": float(np.max(amplitude_b)),
                    "auxiliary_nonzero_count": int(np.count_nonzero(auxiliary)),
                    "scope_state": last_status.get("state"),
                    "scope_healthy": last_status.get("healthy"),
                    "scope_consecutive_failures": last_status.get(
                        "consecutive_failures"
                    ),
                }
            )

            if len(rows) <= args.max_saved_frames:
                np.savez_compressed(
                    frames_dir / f"frame_{sequence:09d}.npz",
                    amplitude_signal_a=amplitude_a,
                    amplitude_signal_b=amplitude_b,
                    error_signal_q10=error_q10,
                    auxiliary_signal=auxiliary,
                    frame_metadata=json.dumps(metadata),
                )
            sleep(args.poll_interval)
    finally:
        if getattr(client, "connection", None) is not None:
            client.disconnect()

    if rows:
        with (output_dir / "frames.csv").open(
            "w", encoding="utf-8", newline=""
        ) as output:
            writer = csv.DictWriter(output, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    elapsed_between_frames = sum(arrival_intervals)
    summary = {
        "host": args.host,
        "requested_duration_s": args.duration,
        "received_frames": len(rows),
        "saved_frames": min(len(rows), args.max_saved_frames),
        "invalid_payload_polls": invalid_payloads,
        "sequence_gaps": sequence_gaps,
        "observed_frame_rate_hz": (
            (len(rows) - 1) / elapsed_between_frames
            if len(rows) > 1 and elapsed_between_frames > 0
            else None
        ),
        "interarrival_mean_s": mean(arrival_intervals) if arrival_intervals else None,
        "interarrival_p95_s": percentile(arrival_intervals, 95),
        "interarrival_max_s": max(arrival_intervals) if arrival_intervals else None,
        "last_scope_status": last_status,
    }
    with (output_dir / "summary.json").open("w", encoding="utf-8") as output:
        json.dump(summary, output, indent=2, ensure_ascii=False)

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"Stage 7 capture written to {output_dir}")
    if not rows:
        raise RuntimeError("No valid display frames were received")


if __name__ == "__main__":
    main()
