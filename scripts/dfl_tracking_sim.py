"""Standalone demodulation-frequency-lock (DFL) tracking simulation.

This script does not touch the gateware.  It simulates the DFL concept shown in
the timing-discriminator diagram:

    heterodyne signal -> NCO demodulation -> LPF/baseband phase
    -> phase/frequency error detector -> loop filter -> NCO frequency update

The simulated loop uses the same core idea as the unused gateware prototype:
it estimates the residual baseband phase increment between successive samples,
filters that frequency error, and integrates the estimated frequency into the
NCO frequency command.

Outputs:
    outputs/dfl_tracking_sim.csv
    outputs/dfl_tracking_sim.svg
"""

from __future__ import annotations

import argparse
import csv
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np


TWOPI = 2.0 * math.pi


@dataclass(frozen=True)
class DFLParameters:
    sample_rate_hz: float = 125_000_000.0
    decimation: int = 125
    duration_s: float = 0.012
    nominal_beat_hz: float = 10_000_000.0
    initial_nco_error_hz: float = 0.0
    phase_noise_std_rad: float = 0.035
    amplitude_noise_std: float = 0.035
    fade_start_s: float = 0.0065
    fade_duration_s: float = 0.0012
    fade_amplitude: float = 0.25
    detector_alpha: float = 0.025
    loop_alpha: float = 0.010
    loop_gain: float = 0.020
    max_frequency_step_hz: float = 4_000.0
    enable_delay_s: float = 300e-6

    @property
    def update_rate_hz(self) -> float:
        return self.sample_rate_hz / self.decimation

    @property
    def dt_s(self) -> float:
        return 1.0 / self.update_rate_hz


def wrap_pi(phase_rad: np.ndarray | float) -> np.ndarray | float:
    return (phase_rad + math.pi) % TWOPI - math.pi


def true_frequency_profile(time_s: np.ndarray, params: DFLParameters) -> np.ndarray:
    """Create a heterodyne beat frequency with drift, vibration, and a step."""

    drift = 70_000.0 * time_s
    vibration = 7_000.0 * np.sin(TWOPI * 180.0 * time_s)
    slow_wander = 3_500.0 * np.sin(TWOPI * 43.0 * time_s + 0.4)
    step = np.where(time_s >= 0.004, 18_000.0, 0.0)
    return params.nominal_beat_hz + drift + vibration + slow_wander + step


def amplitude_profile(time_s: np.ndarray, params: DFLParameters) -> np.ndarray:
    fade_end = params.fade_start_s + params.fade_duration_s
    in_fade = (time_s >= params.fade_start_s) & (time_s < fade_end)
    scintillation = 1.0 + 0.10 * np.sin(TWOPI * 95.0 * time_s + 1.1)
    return np.where(in_fade, params.fade_amplitude, scintillation)


def complex_lowpass(prev: complex, sample: complex, alpha: float) -> complex:
    return prev + alpha * (sample - prev)


def simulate(params: DFLParameters, seed: int) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    n_samples = int(round(params.duration_s * params.update_rate_hz))
    time_s = np.arange(n_samples) * params.dt_s
    true_freq_hz = true_frequency_profile(time_s, params)
    amp = amplitude_profile(time_s, params)

    true_phase = np.cumsum(TWOPI * true_freq_hz * params.dt_s)
    measured_phase = true_phase + rng.normal(0.0, params.phase_noise_std_rad, n_samples)
    measured_amp = np.maximum(
        0.02,
        amp * (1.0 + rng.normal(0.0, params.amplitude_noise_std, n_samples)),
    )
    rf = measured_amp * np.exp(1j * measured_phase)

    nco_no_lock_hz = np.full(n_samples, params.nominal_beat_hz + params.initial_nco_error_hz)
    nco_lock_hz = np.empty(n_samples)
    residual_no_lock_hz = np.empty(n_samples)
    residual_lock_hz = np.empty(n_samples)
    estimated_error_hz = np.empty(n_samples)
    filtered_error_hz = np.empty(n_samples)
    baseband_phase_lock = np.empty(n_samples)
    baseband_phase_no_lock = np.empty(n_samples)
    baseband_amp_lock = np.empty(n_samples)

    nco_phase_lock = 0.0
    nco_phase_no_lock = 0.0
    nco_freq = params.nominal_beat_hz + params.initial_nco_error_hz
    bb_prev = 0.0 + 0.0j
    bb_lpf = 0.0 + 0.0j
    bb_no_lock_lpf = 0.0 + 0.0j
    error_lpf = 0.0

    for idx, sample in enumerate(rf):
        nco_phase_lock += TWOPI * nco_freq * params.dt_s
        nco_phase_no_lock += TWOPI * nco_no_lock_hz[idx] * params.dt_s

        mixed = sample * np.exp(-1j * nco_phase_lock)
        mixed_no_lock = sample * np.exp(-1j * nco_phase_no_lock)

        bb_lpf = complex_lowpass(bb_lpf, mixed, params.detector_alpha)
        bb_no_lock_lpf = complex_lowpass(bb_no_lock_lpf, mixed_no_lock, params.detector_alpha)

        if idx == 0:
            phase_step = 0.0
        else:
            phase_step = math.atan2(
                (bb_lpf * np.conj(bb_prev)).imag,
                (bb_lpf * np.conj(bb_prev)).real,
            )

        raw_error_hz = phase_step / (TWOPI * params.dt_s)
        if time_s[idx] >= params.enable_delay_s:
            error_lpf += params.loop_alpha * (raw_error_hz - error_lpf)
            correction_hz = np.clip(
                params.loop_gain * error_lpf,
                -params.max_frequency_step_hz,
                params.max_frequency_step_hz,
            )
            nco_freq += correction_hz
        else:
            raw_error_hz = 0.0
            error_lpf = 0.0

        nco_lock_hz[idx] = nco_freq
        residual_no_lock_hz[idx] = true_freq_hz[idx] - nco_no_lock_hz[idx]
        residual_lock_hz[idx] = true_freq_hz[idx] - nco_freq
        estimated_error_hz[idx] = raw_error_hz
        filtered_error_hz[idx] = error_lpf
        baseband_phase_lock[idx] = math.atan2(bb_lpf.imag, bb_lpf.real)
        baseband_phase_no_lock[idx] = math.atan2(bb_no_lock_lpf.imag, bb_no_lock_lpf.real)
        baseband_amp_lock[idx] = abs(bb_lpf)
        bb_prev = bb_lpf

    baseband_phase_lock_unwrapped = np.unwrap(baseband_phase_lock)
    baseband_phase_no_lock_unwrapped = np.unwrap(baseband_phase_no_lock)

    return {
        "time_s": time_s,
        "true_freq_hz": true_freq_hz,
        "nco_no_lock_hz": nco_no_lock_hz,
        "nco_lock_hz": nco_lock_hz,
        "residual_no_lock_hz": residual_no_lock_hz,
        "residual_lock_hz": residual_lock_hz,
        "estimated_error_hz": estimated_error_hz,
        "filtered_error_hz": filtered_error_hz,
        "baseband_phase_no_lock_rad": baseband_phase_no_lock_unwrapped,
        "baseband_phase_lock_rad": baseband_phase_lock_unwrapped,
        "baseband_amp_lock": baseband_amp_lock,
        "amplitude": amp,
    }


def write_csv(path: Path, sim: dict[str, np.ndarray]) -> None:
    keys = [
        "time_s",
        "true_freq_hz",
        "nco_no_lock_hz",
        "nco_lock_hz",
        "residual_no_lock_hz",
        "residual_lock_hz",
        "estimated_error_hz",
        "filtered_error_hz",
        "baseband_phase_no_lock_rad",
        "baseband_phase_lock_rad",
        "baseband_amp_lock",
        "amplitude",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(keys)
        for row in zip(*(sim[key] for key in keys)):
            writer.writerow(row)


def polyline(xs: np.ndarray, ys: np.ndarray) -> str:
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in zip(xs, ys))


def panel_svg(
    x: np.ndarray,
    series: list[tuple[str, np.ndarray, str]],
    x0: float,
    y0: float,
    width: float,
    height: float,
    title: str,
    ylabel: str,
    x_limits: tuple[float, float] | None = None,
    y_limits: tuple[float, float] | None = None,
) -> list[str]:
    if y_limits is None:
        finite = np.concatenate([values[np.isfinite(values)] for _, values, _ in series])
        ymin = float(np.min(finite))
        ymax = float(np.max(finite))
    else:
        ymin, ymax = y_limits
    if math.isclose(ymin, ymax):
        ymin -= 1.0
        ymax += 1.0
    if y_limits is None:
        pad = 0.08 * (ymax - ymin)
        ymin -= pad
        ymax += pad
    if x_limits is None:
        xmin = float(np.min(x))
        xmax = float(np.max(x))
    else:
        xmin, xmax = x_limits
    sx = x0 + (x - xmin) / (xmax - xmin) * width

    parts = [
        f'<text x="{x0}" y="{y0 - 14}" class="title">{title}</text>',
        f'<text x="{x0}" y="{y0 - 2}" class="axis">{ylabel}</text>',
        f'<rect x="{x0}" y="{y0}" width="{width}" height="{height}" class="plot-bg"/>',
        f'<line x1="{x0}" y1="{y0 + height}" x2="{x0 + width}" y2="{y0 + height}" class="axis-line"/>',
        f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y0 + height}" class="axis-line"/>',
        f'<text x="{x0}" y="{y0 + height + 16}" class="tick">{xmin * 1e3:.2f} ms</text>',
        f'<text x="{x0 + width - 58}" y="{y0 + height + 16}" class="tick">{xmax * 1e3:.2f} ms</text>',
        f'<text x="{x0 - 62}" y="{y0 + 10}" class="tick">{ymax:.3g}</text>',
        f'<text x="{x0 - 62}" y="{y0 + height}" class="tick">{ymin:.3g}</text>',
    ]
    legend_x = x0 + width - 185
    legend_y = y0 + 18
    for idx, (name, values, color) in enumerate(series):
        sy = y0 + height - (values - ymin) / (ymax - ymin) * height
        sy = np.clip(sy, y0, y0 + height)
        parts.append(
            f'<polyline points="{polyline(sx, sy)}" fill="none" '
            f'stroke="{color}" stroke-width="1.55"/>'
        )
        ly = legend_y + idx * 16
        parts.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 24}" y2="{ly}" stroke="{color}" stroke-width="2"/>')
        parts.append(f'<text x="{legend_x + 30}" y="{ly + 4}" class="legend">{name}</text>')
    return parts


def write_svg(path: Path, sim: dict[str, np.ndarray], params: DFLParameters) -> None:
    time_s = sim["time_s"]
    x_limits = (0.0, params.duration_s)
    nominal_mhz = params.nominal_beat_hz / 1e6
    enable_ms = params.enable_delay_s * 1e3
    grid_x = 92 + params.enable_delay_s / params.duration_s * 940

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="360" viewBox="0 0 1120 360">',
        "<style>",
        "text{font-family:Segoe UI,Arial,sans-serif;fill:#17202a}",
        ".title{font-size:17px;font-weight:700}",
        ".axis,.legend,.tick{font-size:12px}",
        ".plot-bg{fill:#fbfbf7;stroke:#d6d3c8}",
        ".axis-line{stroke:#4b5563;stroke-width:1}",
        "</style>",
        '<text x="42" y="36" style="font-size:24px;font-weight:700">Demodulation Frequency Lock Tracking Simulation</text>',
        f'<text x="42" y="58" style="font-size:13px">Only the beat-frequency tracking panel is shown; diagnostic panels are disabled in code comments.</text>',
        f'<line x1="{grid_x:.2f}" y1="104" x2="{grid_x:.2f}" y2="274" stroke="#64748b" stroke-width="1" stroke-dasharray="5,5"/>',
        f'<text x="{grid_x + 6:.2f}" y="100" class="tick">DFL enabled at {enable_ms:.1f} ms</text>',
    ]
    panels = [
        (
            [
                ("true beat", sim["true_freq_hz"] / 1e6, "#1d4ed8"),
                ("NCO with DFL", sim["nco_lock_hz"] / 1e6, "#dc2626"),
                ("NCO no lock", sim["nco_no_lock_hz"] / 1e6, "#94a3b8"),
            ],
            "Beat frequency tracking around 10 MHz",
            "MHz",
            (nominal_mhz - 0.010, nominal_mhz + 0.040),
        ),
    ]

    # Additional diagnostic panels were useful while validating the DFL model,
    # but are intentionally not drawn in the final figure.
    #
    # disabled_panels = [
    #     (
    #         [
    #             ("residual no lock", sim["residual_no_lock_hz"] / 1e3, "#94a3b8"),
    #             ("residual with DFL", sim["residual_lock_hz"] / 1e3, "#16a34a"),
    #         ],
    #         "Residual demodulation frequency error",
    #         "kHz",
    #         (-10.0, 40.0),
    #     ),
    #     (
    #         [
    #             ("phase no lock", sim["baseband_phase_no_lock_rad"], "#9333ea"),
    #             ("phase with DFL", sim["baseband_phase_lock_rad"], "#ea580c"),
    #         ],
    #         "Unwrapped baseband phase after demodulation",
    #         "rad",
    #         (-50.0, 1200.0),
    #     ),
    #     (
    #         [
    #             ("raw phase-step estimate", sim["estimated_error_hz"] / 1e3, "#0f766e"),
    #             ("filtered loop error", sim["filtered_error_hz"] / 1e3, "#be123c"),
    #         ],
    #         "DFL phase detector and loop filter",
    #         "kHz",
    #         (-50.0, 50.0),
    #     ),
    #     (
    #         [
    #             ("input amplitude", sim["amplitude"], "#475569"),
    #             ("LPF baseband amplitude", sim["baseband_amp_lock"], "#0891b2"),
    #         ],
    #         "Amplitude and fade interval",
    #         "a.u.",
    #         (0.0, 1.25),
    #     ),
    # ]

    for idx, (series, title, ylabel, y_limits) in enumerate(panels):
        parts.extend(
            panel_svg(
                time_s,
                series,
                92,
                115 + idx * 162,
                940,
                150,
                title,
                ylabel,
                x_limits=x_limits,
                y_limits=y_limits,
            )
        )
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--duration", type=float, default=DFLParameters.duration_s)
    parser.add_argument("--nominal-beat-hz", type=float, default=DFLParameters.nominal_beat_hz)
    parser.add_argument("--loop-alpha", type=float, default=DFLParameters.loop_alpha)
    parser.add_argument("--loop-gain", type=float, default=DFLParameters.loop_gain)
    parser.add_argument("--detector-alpha", type=float, default=DFLParameters.detector_alpha)
    parser.add_argument("--initial-error-hz", type=float, default=DFLParameters.initial_nco_error_hz)
    parser.add_argument("--enable-delay", type=float, default=DFLParameters.enable_delay_s)
    parser.add_argument("--seed", type=int, default=11)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    params = DFLParameters(
        duration_s=args.duration,
        nominal_beat_hz=args.nominal_beat_hz,
        loop_alpha=args.loop_alpha,
        loop_gain=args.loop_gain,
        detector_alpha=args.detector_alpha,
        initial_nco_error_hz=args.initial_error_hz,
        enable_delay_s=args.enable_delay,
    )
    sim = simulate(params, args.seed)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.output_dir / "dfl_tracking_sim.csv"
    svg_path = args.output_dir / "dfl_tracking_sim.svg"
    write_csv(csv_path, sim)
    write_svg(svg_path, sim, params)

    settle_start = int(0.45 * len(sim["time_s"]))
    no_lock_rms = float(np.sqrt(np.mean(sim["residual_no_lock_hz"][settle_start:] ** 2)))
    lock_rms = float(np.sqrt(np.mean(sim["residual_lock_hz"][settle_start:] ** 2)))
    final_error = float(sim["residual_lock_hz"][-1])
    improvement = no_lock_rms / lock_rms if lock_rms > 0 else math.inf

    print("DFL tracking simulation complete")
    print(f"  update rate = {params.update_rate_hz / 1e6:.3f} MHz")
    print(f"  nominal beat = {params.nominal_beat_hz / 1e6:.3f} MHz")
    print(f"  true beat range = {np.min(sim['true_freq_hz']) / 1e6:.6f} to {np.max(sim['true_freq_hz']) / 1e6:.6f} MHz")
    print(f"  initial NCO frequency = {(params.nominal_beat_hz + params.initial_nco_error_hz) / 1e6:.6f} MHz")
    print(f"  initial NCO error = {params.initial_nco_error_hz / 1e3:.2f} kHz")
    print(f"  DFL enable delay = {params.enable_delay_s * 1e6:.1f} us")
    print(f"  residual RMS without lock = {no_lock_rms / 1e3:.2f} kHz")
    print(f"  residual RMS with DFL = {lock_rms / 1e3:.2f} kHz")
    print(f"  RMS improvement = {improvement:.1f}x")
    print(f"  final residual = {final_error:.1f} Hz")
    print(f"  wrote {csv_path}")
    print(f"  wrote {svg_path}")


if __name__ == "__main__":
    main()
