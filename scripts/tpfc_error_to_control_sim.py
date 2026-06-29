"""Simulate timing-error calibration and TPFC control commands.

This standalone script implements the two steps discussed in the Caldwell
time-transfer / TPFC papers:

1. Convert the normalized discriminator error
       E = (|V1| - |V2|) / (|V1| + |V2|)
   into a timing offset using a calibration function delta_t = f_td(E).

2. Convert the timing correction into TPFC phase-control commands.  In this
   optical-band model, the two controlled comb teeth are placed around a
   1550-nm spectrum with 15-nm FWHM bandwidth:
       f_center ~= 193.414 THz
       f_high - f_low ~= 1.873 THz
   Following the ranging/tracking implementation in the paper, the high-
   frequency PLL phase is held fixed and the low-frequency PLL phase is changed:
       Delta X = Delta theta_low / (2*pi*(f_high - f_low))
   so
       theta_low = 2*pi*(f_high - f_low)*X.

The papers determine f_td(E) from a shorted-link calibration.  Because those
calibration coefficients are apparatus-specific and are not tabulated in the
paper text, this script builds a replaceable calibration from a two-channel
lead/lag Gaussian timing discriminator model using paper-like parameters.

Outputs:
    outputs/tpfc_error_to_control_sim.csv
    outputs/tpfc_error_to_control_sim.svg
"""

from __future__ import annotations

import argparse
import csv
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np


FS = 1e-15
NS = 1e-9
MHZ = 1e6
THZ = 1e12
TWOPI = 2.0 * math.pi
C_M_PER_S = 299_792_458.0


@dataclass(frozen=True)
class PaperLikeParameters:
    """Default values taken from, or chosen to match, the paper examples."""

    # TPFC / comb parameters.
    f_rep_hz: float = 200.0 * MHZ
    center_wavelength_nm: float = 1550.0
    spectrum_fwhm_nm: float = 15.0

    # Timing-discriminator parameters.
    pulse_fwhm_fs: float = 235.0
    discriminator_fwhm_fs: float = 546.0
    lead_lag_separation_fs: float = 235.0
    calibration_span_fs: float = 2.0 * 235.0

    # Tracking demonstration parameters.
    update_rate_hz: float = 26_000.0
    duration_s: float = 0.08
    slew_rate_ns_per_s: float = 4.0
    detector_noise_std: float = 0.015

    # TPFC fixed-point command display.
    timing_lsb_as: float = 1.0
    phase_lsb_rad: float = 2.0 * math.pi / 2.0**32

    @property
    def center_frequency_hz(self) -> float:
        return C_M_PER_S / (self.center_wavelength_nm * 1e-9)

    @property
    def spectrum_fwhm_hz(self) -> float:
        wavelength_m = self.center_wavelength_nm * 1e-9
        bandwidth_m = self.spectrum_fwhm_nm * 1e-9
        return C_M_PER_S * bandwidth_m / wavelength_m**2

    @property
    def first_tooth_hz(self) -> float:
        return self.center_frequency_hz - 0.5 * self.spectrum_fwhm_hz

    @property
    def nth_tooth_hz(self) -> float:
        return self.center_frequency_hz + 0.5 * self.spectrum_fwhm_hz


def gaussian_response(time_fs: np.ndarray, center_fs: float, fwhm_fs: float) -> np.ndarray:
    """Return a unit-height Gaussian timing-discriminator envelope."""

    sigma_fs = fwhm_fs / (2.0 * math.sqrt(2.0 * math.log(2.0)))
    return np.exp(-0.5 * ((time_fs - center_fs) / sigma_fs) ** 2)


def discriminator_error_from_time(time_fs: np.ndarray, params: PaperLikeParameters) -> np.ndarray:
    """Model the normalized lead/lag discriminator error E(delta_t)."""

    half_sep = 0.5 * params.lead_lag_separation_fs
    v1 = gaussian_response(time_fs, -half_sep, params.discriminator_fwhm_fs)
    v2 = gaussian_response(time_fs, +half_sep, params.discriminator_fwhm_fs)
    denom = v1 + v2
    return np.divide(v1 - v2, denom, out=np.zeros_like(denom), where=denom > 0)


class TimingCalibration:
    """Invert a monotonic calibration curve delta_t -> E."""

    def __init__(self, params: PaperLikeParameters, points: int = 20_001) -> None:
        time_fs = np.linspace(
            -params.calibration_span_fs,
            params.calibration_span_fs,
            points,
        )
        error = discriminator_error_from_time(time_fs, params)

        # np.interp requires an ascending x-axis.  The sign depends on the
        # lead/lag channel convention, so sort rather than assuming direction.
        order = np.argsort(error)
        self.error_axis = error[order]
        self.time_axis_fs = time_fs[order]
        self.min_error = float(self.error_axis[0])
        self.max_error = float(self.error_axis[-1])

    def error_to_time_fs(self, error: np.ndarray) -> np.ndarray:
        clipped = np.clip(error, self.min_error, self.max_error)
        return np.interp(clipped, self.error_axis, self.time_axis_fs)


def rate_limit(target_fs: np.ndarray, update_rate_hz: float, slew_rate_ns_per_s: float) -> np.ndarray:
    """Apply TPFC timing slew-rate limiting to a requested timing trajectory."""

    max_step_fs = slew_rate_ns_per_s * NS / update_rate_hz / FS
    out = np.empty_like(target_fs)
    out[0] = target_fs[0]
    for idx in range(1, len(target_fs)):
        delta = target_fs[idx] - out[idx - 1]
        out[idx] = out[idx - 1] + np.clip(delta, -max_step_fs, max_step_fs)
    return out


def timing_to_tpfc_control(
    timing_fs: np.ndarray,
    params: PaperLikeParameters,
    hold_theta_cn_zero: bool = True,
    pulse_phase_rad: float = 0.0,
) -> dict[str, np.ndarray | float]:
    """Convert desired comb timing X to TPFC control phase commands.

    If hold_theta_cn_zero is true, hold the high-frequency optical tooth phase
    fixed and control timing through the low-frequency tooth phase:
        theta_high = 0
        theta_low = 2*pi*(f_high - f_low)*X

    Otherwise, use the optical two-tooth linear transform for illustrating the
    full coordinate transform:
        theta_low = pulse_phase + 2*pi*f_low*X
        theta_high = pulse_phase + 2*pi*f_high*X
    whose difference gives the timing command.  This is the same coordinate
    transform idea as the paper's M matrix, but referenced to two optical teeth
    inside the comb spectrum rather than to the CEO tooth and one optical tooth.
    """

    timing_s = timing_fs * FS
    optical_span_hz = params.nth_tooth_hz - params.first_tooth_hz
    n_eff = optical_span_hz / params.f_rep_hz

    if hold_theta_cn_zero:
        theta_c0 = TWOPI * optical_span_hz * timing_s
        theta_cn = np.zeros_like(theta_c0)
        achieved_timing_fs = (theta_c0 - theta_cn) / (TWOPI * optical_span_hz) / FS
    else:
        theta_c0 = pulse_phase_rad + TWOPI * params.first_tooth_hz * timing_s
        theta_cn = pulse_phase_rad + TWOPI * params.nth_tooth_hz * timing_s
        achieved_timing_fs = (theta_cn - theta_c0) / (TWOPI * optical_span_hz) / FS

    timing_word = np.rint(timing_fs * 1_000.0 / params.timing_lsb_as).astype(np.int64)
    theta_c0_word = np.rint(theta_c0 / params.phase_lsb_rad).astype(np.int64)
    theta_cn_word = np.rint(theta_cn / params.phase_lsb_rad).astype(np.int64)

    return {
        "n_eff": n_eff,
        "optical_span_hz": optical_span_hz,
        "theta_c0_rad": theta_c0,
        "theta_cn_rad": theta_cn,
        "achieved_timing_fs": achieved_timing_fs,
        "timing_word_as": timing_word,
        "theta_c0_word": theta_c0_word,
        "theta_cn_word": theta_cn_word,
    }


def generate_true_timing(time_s: np.ndarray) -> np.ndarray:
    """Create a paper-like tracking trajectory in femtoseconds."""

    slow = 260.0 * np.sin(TWOPI * 37.0 * time_s)
    vibration = 45.0 * np.sin(TWOPI * 850.0 * time_s + 0.7)
    step = np.where(time_s > 0.035, 220.0, 0.0)
    ramp = np.where(time_s > 0.055, -8_000.0 * (time_s - 0.055), 0.0)
    return slow + vibration + step + ramp


def simulate(params: PaperLikeParameters, seed: int) -> dict[str, np.ndarray | float]:
    rng = np.random.default_rng(seed)
    n_samples = int(round(params.duration_s * params.update_rate_hz))
    time_s = np.arange(n_samples) / params.update_rate_hz

    calibration = TimingCalibration(params)
    true_timing_fs = generate_true_timing(time_s)
    clean_error = discriminator_error_from_time(true_timing_fs, params)
    measured_error = np.clip(
        clean_error + rng.normal(0.0, params.detector_noise_std, size=n_samples),
        -1.0,
        1.0,
    )
    estimated_timing_fs = calibration.error_to_time_fs(measured_error)

    # Sign convention: positive estimated timing means the tracking comb should
    # be advanced by that amount to follow the incoming pulse in this model.
    requested_tpfc_fs = estimated_timing_fs
    commanded_tpfc_fs = rate_limit(
        requested_tpfc_fs,
        params.update_rate_hz,
        params.slew_rate_ns_per_s,
    )
    control = timing_to_tpfc_control(commanded_tpfc_fs, params)

    return {
        "time_s": time_s,
        "true_timing_fs": true_timing_fs,
        "clean_error": clean_error,
        "measured_error": measured_error,
        "estimated_timing_fs": estimated_timing_fs,
        "requested_tpfc_fs": requested_tpfc_fs,
        "commanded_tpfc_fs": commanded_tpfc_fs,
        **control,
    }


def write_csv(path: Path, sim: dict[str, np.ndarray | float]) -> None:
    array_keys = [
        "time_s",
        "true_timing_fs",
        "clean_error",
        "measured_error",
        "estimated_timing_fs",
        "requested_tpfc_fs",
        "commanded_tpfc_fs",
        "theta_c0_rad",
        "theta_cn_rad",
        "achieved_timing_fs",
        "timing_word_as",
        "theta_c0_word",
        "theta_cn_word",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(array_keys)
        for row in zip(*(sim[key] for key in array_keys)):
            writer.writerow(row)


def sampled_indices(length: int, points: int) -> np.ndarray:
    return np.unique(np.linspace(0, length - 1, min(points, length), dtype=int))


def write_pll_control_table(path: Path, sim: dict[str, np.ndarray | float], points: int = 200) -> None:
    """Export the paper-like tracking control data that used to be shown as plot 2."""

    indices = sampled_indices(len(sim["time_s"]), points)
    theta_c0_cycles = sim["theta_c0_rad"] / TWOPI
    feedback_error_fs = sim["achieved_timing_fs"] - sim["commanded_tpfc_fs"]
    theta_n_fixed_rad = float(sim["theta_cn_rad"][0])

    keys = [
        "sample_index",
        "time_ms",
        "input_error_E",
        "estimated_timing_fs",
        "control_input_timing_fs",
        "theta_0_rad",
        "theta_N_fixed_rad",
        "theta_0_cycles",
        "feedback_timing_fs",
        "feedback_error_fs",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(keys)
        for idx in indices:
            writer.writerow(
                [
                    int(idx),
                    sim["time_s"][idx] * 1e3,
                    sim["measured_error"][idx],
                    sim["estimated_timing_fs"][idx],
                    sim["commanded_tpfc_fs"][idx],
                    sim["theta_c0_rad"][idx],
                    theta_n_fixed_rad,
                    theta_c0_cycles[idx],
                    sim["achieved_timing_fs"][idx],
                    feedback_error_fs[idx],
                ]
            )


def polyline(points_x: np.ndarray, points_y: np.ndarray) -> str:
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in zip(points_x, points_y))


def panel_svg(
    series: list[tuple[str, np.ndarray, np.ndarray, str, str]],
    x0: float,
    y0: float,
    width: float,
    height: float,
    title: str,
    ylabel: str,
    xlabel: str,
    x_limits: tuple[float, float],
    y_limits: tuple[float, float],
    markers: list[tuple[str, float, float, str]] | None = None,
) -> list[str]:
    ymin, ymax = y_limits
    if math.isclose(ymin, ymax):
        ymin -= 1.0
        ymax += 1.0

    xmin, xmax = x_limits

    parts = [
        f'<text x="{x0}" y="{y0 - 14}" class="title">{title}</text>',
        f'<text x="{x0}" y="{y0 - 2}" class="axis">{ylabel}</text>',
        f'<rect x="{x0}" y="{y0}" width="{width}" height="{height}" class="plot-bg"/>',
        f'<line x1="{x0}" y1="{y0 + height}" x2="{x0 + width}" y2="{y0 + height}" class="axis-line"/>',
        f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y0 + height}" class="axis-line"/>',
        f'<text x="{x0}" y="{y0 + height + 16}" class="tick">{xmin:.3g} {xlabel}</text>',
        f'<text x="{x0 + width - 76}" y="{y0 + height + 16}" class="tick">{xmax:.3g} {xlabel}</text>',
        f'<text x="{x0 - 54}" y="{y0 + 10}" class="tick">{ymax:.3g}</text>',
        f'<text x="{x0 - 54}" y="{y0 + height}" class="tick">{ymin:.3g}</text>',
    ]

    for label, marker_x, marker_y, color in markers or []:
        px = x0 + (marker_x - xmin) / (xmax - xmin) * width
        py = y0 + height - (marker_y - ymin) / (ymax - ymin) * height
        if x0 <= px <= x0 + width and y0 <= py <= y0 + height:
            parts.extend(
                [
                    f'<line x1="{px:.2f}" y1="{y0}" x2="{px:.2f}" y2="{y0 + height}" stroke="{color}" stroke-width="1" stroke-dasharray="4,4"/>',
                    f'<line x1="{x0}" y1="{py:.2f}" x2="{x0 + width}" y2="{py:.2f}" stroke="{color}" stroke-width="1" stroke-dasharray="4,4"/>',
                    f'<circle cx="{px:.2f}" cy="{py:.2f}" r="5" fill="{color}" stroke="#ffffff" stroke-width="1.5"/>',
                    f'<text x="{px + 8:.2f}" y="{py - 8:.2f}" class="legend">{label}</text>',
                ]
            )

    legend_x = x0 + width - 170
    legend_y = y0 + 18
    for idx, (name, x_values, values, color, stroke_style) in enumerate(series):
        sx = x0 + (x_values - xmin) / (xmax - xmin) * width
        sx = np.clip(sx, x0, x0 + width)
        sy = y0 + height - (values - ymin) / (ymax - ymin) * height
        sy = np.clip(sy, y0, y0 + height)
        parts.append(
            f'<polyline points="{polyline(sx, sy)}" fill="none" '
            f'stroke="{color}" stroke-width="1.8" {stroke_style}/>'
        )
        ly = legend_y + idx * 16
        parts.append(f'<line x1="{legend_x}" y1="{ly}" x2="{legend_x + 22}" y2="{ly}" stroke="{color}" stroke-width="2" {stroke_style}/>')
        parts.append(f'<text x="{legend_x + 28}" y="{ly + 4}" class="legend">{name}</text>')
    return parts


def write_svg(path: Path, sim: dict[str, np.ndarray | float]) -> None:
    time_s = sim["time_s"]
    calibration = TimingCalibration(PaperLikeParameters())
    measured_order = np.argsort(sim["measured_error"])
    time_ms = time_s * 1e3
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="560" viewBox="0 0 1120 560">',
        "<style>",
        "text{font-family:Segoe UI,Arial,sans-serif;fill:#17202a}",
        ".title{font-size:17px;font-weight:700}",
        ".axis,.legend,.tick{font-size:12px}",
        ".plot-bg{fill:#fbfbf7;stroke:#d6d3c8}",
        ".axis-line{stroke:#4b5563;stroke-width:1}",
        "</style>",
        '<text x="40" y="36" style="font-size:24px;font-weight:700">Error signal to TPFC control simulation</text>',
        '<text x="40" y="58" style="font-size:13px">Defaults: center=1550 nm, spectrum FWHM=15 nm (~1.87 THz), pulse FWHM~235 fs, update=26 kHz, slew=4 ns/s.</text>',
        '<text x="40" y="76" style="font-size:13px">Paper-like tracking mode: theta_N is held fixed, theta_0 changes to steer timing; PLL command data is exported as a table.</text>',
    ]
    panels = [
        (
            [
                ("calibration f_td(E)", calibration.error_axis, calibration.time_axis_fs, "#1d4ed8", ""),
                (
                    "measured samples",
                    sim["measured_error"][measured_order],
                    sim["estimated_timing_fs"][measured_order],
                    "#dc2626",
                    'stroke-dasharray="3,3"',
                ),
            ],
            "1. Error signal converted to timing offset",
            "fs",
            "E",
            (-1.0, 1.0),
            (-550.0, 550.0),
            [("E=0, dt=0 fs", 0.0, 0.0, "#111827")],
        ),
        (
            [
                ("input timing offset", time_ms, sim["estimated_timing_fs"], "#dc2626", 'stroke-dasharray="5,4"'),
                ("feedback from PLL controls", time_ms, sim["achieved_timing_fs"], "#0f766e", ""),
            ],
            "2. Timing feedback produced by theta_0 control with theta_N fixed",
            "fs",
            "ms",
            (0.0, float(np.max(time_ms))),
            (-550.0, 550.0),
            None,
        ),
    ]
    for idx, (series, title, ylabel, xlabel, x_limits, y_limits, markers) in enumerate(panels):
        parts.extend(panel_svg(series, 86, 126 + idx * 200, 940, 140, title, ylabel, xlabel, x_limits, y_limits, markers))
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--duration", type=float, default=PaperLikeParameters.duration_s)
    parser.add_argument("--update-rate", type=float, default=PaperLikeParameters.update_rate_hz)
    parser.add_argument("--slew-rate-ns-s", type=float, default=PaperLikeParameters.slew_rate_ns_per_s)
    parser.add_argument("--noise-std", type=float, default=PaperLikeParameters.detector_noise_std)
    parser.add_argument("--seed", type=int, default=7)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    params = PaperLikeParameters(
        duration_s=args.duration,
        update_rate_hz=args.update_rate,
        slew_rate_ns_per_s=args.slew_rate_ns_s,
        detector_noise_std=args.noise_std,
    )
    sim = simulate(params, args.seed)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.output_dir / "tpfc_error_to_control_sim.csv"
    pll_table_path = args.output_dir / "tpfc_pll_control_table.csv"
    svg_path = args.output_dir / "tpfc_error_to_control_sim.svg"
    write_csv(csv_path, sim)
    write_pll_control_table(pll_table_path, sim)
    write_svg(svg_path, sim)

    error_rms_fs = float(np.sqrt(np.mean((sim["estimated_timing_fs"] - sim["true_timing_fs"]) ** 2)))
    command_lag_rms_fs = float(np.sqrt(np.mean((sim["commanded_tpfc_fs"] - sim["requested_tpfc_fs"]) ** 2)))
    theta_span_cycles = float((np.max(sim["theta_c0_rad"]) - np.min(sim["theta_c0_rad"])) / TWOPI)

    print("TPFC error-to-control simulation complete")
    print(f"  center wavelength = {params.center_wavelength_nm:.1f} nm")
    print(f"  spectrum FWHM = {params.spectrum_fwhm_nm:.1f} nm ({params.spectrum_fwhm_hz / THZ:.3f} THz)")
    print(f"  transform-limited Gaussian pulse FWHM ~= {params.pulse_fwhm_fs:.1f} fs")
    print(f"  optical teeth = {params.first_tooth_hz / THZ:.3f} THz / {params.nth_tooth_hz / THZ:.3f} THz")
    print(f"  optical tooth span = {sim['optical_span_hz'] / THZ:.3f} THz")
    print(f"  effective optical-band mode span N = {sim['n_eff']:.3e}")
    print(f"  calibration RMS timing error = {error_rms_fs:.2f} fs")
    print(f"  slew-limiter RMS command lag = {command_lag_rms_fs:.2f} fs")
    print(f"  theta_C0 span = {theta_span_cycles:.2f} cycles")
    print(f"  wrote {csv_path}")
    print(f"  wrote {pll_table_path}")
    print(f"  wrote {svg_path}")


if __name__ == "__main__":
    main()
