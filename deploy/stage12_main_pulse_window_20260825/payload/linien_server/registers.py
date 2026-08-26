# This file is part of Linien and based on redpid.
#
# Copyright (C) 2016-2024 Linien Authors (https://github.com/linien-org/linien#license)
#
# Linien is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Linien is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Linien.  If not, see <http://www.gnu.org/licenses/>.

from typing import Optional

import numpy as np
import rpyc
from linien_common.common import FilterType, MHz, convert_channel_mixing_value
from linien_common.config import ACQUISITION_PORT, DEFAULT_SWEEP_SPEED
from linien_server.parameters import Parameters

from linien_server import csrmap
from linien_server.iir_coeffs import make_filter
from linien_server.tracking.fixed_point_utils import FixedPointConverter

# Keep automatic filters from opening too wide at high modulation frequencies.
# This reduces wideband noise spikes when no signal is present.
AUTO_FILTER_MAX_FREQUENCY_HZ = 500_000
AMPLITUDE_GAIN_FRACTIONAL_BITS = 12
CORDIC_CIRCULAR_GAIN = 1.646760258121
FPGA_CLOCK_HZ = 125_000_000

SCOPEGEN_SIGNAL_ROUTES = {
    "scopegen_amplitude_a_sel": "err_calc_amplitude_signal_a_out",
    "scopegen_amplitude_b_sel": "err_calc_amplitude_signal_b_out",
    "scopegen_error_signal_q10_sel": "err_calc_out_e",
    "scopegen_auxiliary_signal_sel": "zero",
}


def amplitude_gain_to_raw(gain: float) -> int:
    """Encode user gain together with inverse demodulator-CORDIC gain."""

    return int(
        round(
            float(gain)
            * (1 << AMPLITUDE_GAIN_FRACTIONAL_BITS)
            / CORDIC_CIRCULAR_GAIN
        )
    )


def _scopegen_selector_values() -> dict[str, int]:
    """Return the fixed semantic ScopeGen input-selector values."""

    return {
        selector: csrmap.signals.index(signal)
        for selector, signal in SCOPEGEN_SIGNAL_ROUTES.items()
    }


class Registers:
    """
    This class provides low-level access to the FPGA registers.

    High-level applications should not access this class directly but instead
    communicate by manipulating `Parameters` / `RemoteParameters`.
    """

    def __init__(
        self,
        control,
        parameters: Parameters,
        host: Optional[str] = None,
    ) -> None:
        self.control = control
        self.parameters = parameters

        if host is None:
            # AcquisitionService is imported only on the Red Pitaya since pyrp3 is not
            # available on Windows
            from linien_server.acquisition import AcquisitionService

            self.acquisition = AcquisitionService()
        else:
            # AcquisitionService has to be started manually on the Red Pitaya
            self.acquisition = rpyc.connect(host, ACQUISITION_PORT).root

        self._last_sweep_speed = None
        self._last_raw_acquisition_settings = None
        self._last_recorded_modulation_frequency = int(
            self.parameters.modulation_frequency.value
        )
        self._iir_cache: dict[str, tuple[list[float], list[float]]] = {}

        self.parameters.lock.add_callback(self.acquisition.exposed_set_lock_status)
        self.parameters.fetch_additional_signals.add_callback(
            self.acquisition.exposed_set_fetch_additional_signals, call_immediately=True
        )
        self.parameters.dual_channel.add_callback(
            self.acquisition.exposed_set_dual_channel, call_immediately=True
        )

    def write_registers(self):
        """Writes data from `parameters` to the FPGA."""
        current_modulation_frequency = int(
            self.parameters.modulation_frequency.value
        )

        def max_(val):
            return val if np.abs(val) <= 8191 else (8191 * val / np.abs(val))

        def phase_to_delay(phase):
            return int(phase / 360 * (1 << 14))

        if not self.parameters.dual_channel.value:
            factor_a = 256
            factor_b = 0
        else:
            factor_a, factor_b = convert_channel_mixing_value(
                self.parameters.channel_mixing.value
            )
        pid_amplitude_override = 0
        if self.parameters.pid_feedback_to_sine_enabled.value:
            scale = float(self.parameters.pid_feedback_to_sine_scale.value)
            pid_amplitude_override = int(max_(min(8191, 8191 * scale)))

        lock_changed = self.parameters.lock.value != self.control.exposed_is_locked
        self.control.exposed_is_locked = self.parameters.lock.value

        new = dict(
            # sweep run is 1 by default. The gateware automatically takes care of
            # stopping the sweep run after `request_lock` is set by setting
            # `sweep.clear`
            # logic_sweep_run=1,
            # logic_sweep_pause=int(self.parameters.sweep_pause.value),
            # logic_sweep_step=int(
            #     DEFAULT_SWEEP_SPEED
            #     * self.parameters.sweep_amplitude.value
            #     / (2**self.parameters.sweep_speed.value)
            # ),
            # # NOTE: Sweep center is set by `logic_out_offset`.
            # logic_sweep_min=-1 * max_(self.parameters.sweep_amplitude.value * 8191),
            # logic_sweep_max=max_(self.parameters.sweep_amplitude.value * 8191),
            logic_mod_freq=(
                self.parameters.modulation_frequency.value
                if not self.parameters.pid_only_mode.value
                else 0
            ),
            logic_mod_amp=(
                self.parameters.modulation_amplitude.value
                if (self.parameters.modulation_frequency.value > 0)
                and (not self.parameters.pid_only_mode.value)
                else 0
            ),
            # logic_dual_channel=int(self.parameters.dual_channel.value),
            logic_pid_only_mode=int(self.parameters.pid_only_mode.value),
            logic_pid_enable=int(self.parameters.pid_enabled.value),
            err_calc_amplitude_gain_a=amplitude_gain_to_raw(
                self.parameters.amplitude_gain_a.value
            ),
            err_calc_amplitude_gain_b=amplitude_gain_to_raw(
                self.parameters.amplitude_gain_b.value
            ),
            err_calc_main_pulse_threshold=(
                FixedPointConverter.amplitude_to_cordic_magnitude(
                    self.parameters.main_pulse_threshold.value,
                    csrmap.csr["err_calc_main_pulse_threshold"][2],
                    10,
                )
            ),
            err_calc_main_pulse_window_cycles=int(
                round(
                    float(self.parameters.main_pulse_window_us.value)
                    * FPGA_CLOCK_HZ
                    / 1_000_000
                )
            ),
            logic_chain_a_factor=factor_a,
            logic_chain_b_factor=factor_b,
            logic_chain_a_offset=twos_complement(
                int(self.parameters.offset_a.value), 14
            ),
            logic_chain_b_offset=twos_complement(
                int(self.parameters.offset_b.value), 14
            ),
            logic_out_offset=int(self.parameters.sweep_center.value * 8191),
            logic_combined_offset=twos_complement(
                self.parameters.combined_offset.value, 14
            ),
            logic_analog_out_1=self.parameters.analog_out_1.value,
            logic_analog_out_2=self.parameters.analog_out_2.value,
            logic_analog_out_3=self.parameters.analog_out_3.value,
            sine_source_phase_inc=int(self.parameters.sine_source_frequency.value),
            sine_source_amplitude=int(self.parameters.sine_source_amplitude.value),
            sine_source_am_phase_inc=int(
                self.parameters.sine_source_am_frequency.value
            ),
            sine_source_am_amplitude=int(self.parameters.sine_source_am_amplitude.value),
            sine_source_pid_amplitude=int(pid_amplitude_override),
            sine_source_a_phase_inc=int(self.parameters.sine_source_a_frequency.value),
            sine_source_a_amplitude=int(self.parameters.sine_source_a_amplitude.value),
            sine_source_a_am_phase_inc=int(
                self.parameters.sine_source_a_am_frequency.value
            ),
            sine_source_a_am_amplitude=int(
                self.parameters.sine_source_a_am_amplitude.value
            ),
            sine_source_a_pid_amplitude=0,
            kalman_targets_power_threshold_target_cmd=(
                FixedPointConverter.amplitude_to_cordic_magnitude(
                    self.parameters.tpfc_kalman_power_threshold.value,
                    csrmap.csr["kalman_targets_power_threshold_target_cmd"][2],
                    10,
                )
            ),

            # channel A
            fast_a_demod_delay=(
                phase_to_delay(self.parameters.demodulation_phase_a.value)
                if (self.parameters.modulation_frequency.value > 0)
                and (not self.parameters.pid_only_mode.value)
                else 0
            ),
            fast_a_demod_multiplier=self.parameters.demodulation_multiplier_a.value,
            # fast_a_dfl_enable=int(self.parameters.dfl_enable_a.value),
            # fast_a_dfl_gain=self.parameters.dfl_gain_a.value,
            # fast_a_dfl_phase_to_freq_shift=self.parameters.dfl_phase_to_freq_shift_a.value,
            # fast_a_dfl_smooth_shift=self.parameters.dfl_smooth_shift_a.value,
            fast_a_dx_sel=csrmap.signals.index("zero"),
            fast_a_y_tap=2,
            fast_a_dy_sel=csrmap.signals.index("zero"),
            fast_a_invert=int(self.parameters.invert_a.value),
            # channel B
            fast_b_demod_delay=(
                phase_to_delay(self.parameters.demodulation_phase_b.value)
                if (self.parameters.modulation_frequency.value > 0)
                and (not self.parameters.pid_only_mode.value)
                else 0
            ),
            fast_b_demod_multiplier=self.parameters.demodulation_multiplier_b.value,
            # fast_b_dfl_enable=int(self.parameters.dfl_enable_b.value),
            # fast_b_dfl_gain=self.parameters.dfl_gain_b.value,
            # fast_b_dfl_phase_to_freq_shift=self.parameters.dfl_phase_to_freq_shift_b.value,
            # fast_b_dfl_smooth_shift=self.parameters.dfl_smooth_shift_b.value,
            fast_b_dx_sel=csrmap.signals.index("zero"),
            fast_b_y_tap=2,
            fast_b_dy_sel=csrmap.signals.index("zero"),
            fast_b_invert=int(self.parameters.invert_b.value),
            # Scope frames use the manual software trigger.  Keep the unused
            # external selector on GPIO rather than the removed sweep source.
            scopegen_external_trigger=0,
            gpio_p_oes=0b11111111,
            gpio_n_oes=0b11111111,
            gpio_p_outs=self.parameters.gpio_p_out.value,
            gpio_n_outs=self.parameters.gpio_n_out.value,
            gpio_n_do0_en=csrmap.signals.index("zero"),
            gpio_n_do1_en=csrmap.signals.index("zero"),
            logic_slow_decimation=16,
        )


        # The four Scope lanes have fixed meanings.  Lock and dual-channel state
        # must not silently reroute a frame to unrelated signals.
        new.update(_scopegen_selector_values())

        # filter out values that did not change
        new = dict(
            (k, v)
            for k, v in new.items()
            if (
                (k not in self.control._cached_data)
                or (self.control._cached_data.get(k) != v)
            )
        )
        self.control._cached_data.update(new)

        # pass sweep speed changes to acquisition process
        sweep_changed = self.parameters.sweep_speed.value != self._last_sweep_speed
        if sweep_changed:
            self._last_sweep_speed = self.parameters.sweep_speed.value
            self.acquisition.exposed_set_sweep_speed(self.parameters.sweep_speed.value)

        raw_acquisition_settings = (
            self.parameters.acquisition_raw_enabled.value,
            self.parameters.acquisition_raw_decimation.value,
        )
        if raw_acquisition_settings != self._last_raw_acquisition_settings:
            self._last_raw_acquisition_settings = raw_acquisition_settings
            self.acquisition.exposed_set_raw_acquisition(*raw_acquisition_settings)

        fpga_base_freq = 125e6


        for k, v in new.items():
            self.set(k, int(v))

        kp = self.parameters.p.value
        ki = self.parameters.i.value
        kd = self.parameters.d.value
        slope = self.parameters.target_slope_rising.value
        control_channel, sweep_channel, slow_control_channel = (
            self.parameters.control_channel.value,
            self.parameters.sweep_channel.value,
            self.parameters.slow_control_channel.value,
        )

        def channel_polarity(channel):
            return (
                self.parameters.polarity_fast_out1.value,
                self.parameters.polarity_fast_out2.value,
                self.parameters.polarity_analog_out0.value,
            )[channel]

        if control_channel != sweep_channel:
            if channel_polarity(control_channel) != channel_polarity(sweep_channel):
                slope = not slope

        slow_strength = (
            self.parameters.pid_on_slow_strength.value
            if self.parameters.pid_on_slow_enabled.value
            else 0
        )
        slow_slope = (
            1
            if channel_polarity(slow_control_channel)
            == channel_polarity(control_channel)
            else -1
        )

        for chain in ("a", "b"):
            automatic = getattr(self.parameters, f"filter_automatic_{chain}").value
            # iir_idx means iir_c or iir_d
            for iir_idx in range(2):
                # iir_sub_idx means in-phase signal or quadrature signal
                for iir_sub_idx in range(2):
                    iir_name = (
                        f"fast_{chain}_iir_{('c', 'd')[iir_idx]}_{iir_sub_idx + 1}"
                    )

                    if automatic:
                        filter_enabled = True
                        filter_type = FilterType.LOW_PASS
                        modulation_frequency_hz = (
                                self.parameters.modulation_frequency.value / MHz * 1e6
                        )
                        filter_frequency = min(
                            modulation_frequency_hz / 2,
                            AUTO_FILTER_MAX_FREQUENCY_HZ,
                        )

                        # if the filter frequency is too low (< 10Hz), the IIR doesn't
                        # work properly anymore. In that case, don't filter. This is
                        # also helpful if the raw (not demodulated) signal should be
                        # displayed which can be achieved by setting modulation
                        # frequency to 0.
                        if filter_frequency < 10:
                            filter_enabled = False
                    else:
                        filter_enabled = getattr(
                            self.parameters, f"filter_{iir_idx + 1}_enabled_{chain}"
                        ).value
                        filter_type = getattr(
                            self.parameters, f"filter_{iir_idx + 1}_type_{chain}"
                        ).value
                        filter_frequency = getattr(
                            self.parameters, f"filter_{iir_idx + 1}_frequency_{chain}"
                        ).value

                    if not filter_enabled:
                        self.set_iir(iir_name, *make_filter("P", k=1))
                    else:
                        if filter_type == FilterType.LOW_PASS:
                            self.set_iir(
                                iir_name,
                                *make_filter(
                                    "LP", f=filter_frequency / fpga_base_freq, k=1
                                ),
                            )
                        elif filter_type == FilterType.HIGH_PASS:
                            self.set_iir(
                                iir_name,
                                *make_filter(
                                    "HP", f=filter_frequency / fpga_base_freq, k=1
                                ),
                            )
                        else:
                            raise Exception(
                                f"Unknown filter {filter_type} for {iir_name}"
                            )

        if lock_changed and not self.parameters.lock.value:
            self.set_pid(kp, ki, kd, slope, reset=1, request_lock=0)
        else:
            self.set_pid(kp, ki, kd, slope, reset=0)
            # self.set_slow_pid(slow_strength, slow_slope)

        # Disabled for interactive GUI tuning: automatically recording fast_a I/Q
        # whenever the demodulation frequency changes can stall the server/GUI.
        # Keep _record_fast_a_iq_if_modulation_frequency_changed available for
        # explicit diagnostics, but do not trigger it from normal register writes.
        # self._record_fast_a_iq_if_modulation_frequency_changed(
        #     current_modulation_frequency
        # )

    def _record_fast_a_iq_if_modulation_frequency_changed(
        self, modulation_frequency: int
    ) -> None:
        if modulation_frequency == self._last_recorded_modulation_frequency:
            return

        self._last_recorded_modulation_frequency = modulation_frequency
        if modulation_frequency <= 0 or self.parameters.pid_only_mode.value:
            return

        self.acquisition.exposed_record_fast_a_iq_average(
            modulation_frequency
        )

    def set_pid(self, p, i, d, slope, reset=None, request_lock=None):

        sign = -1 if slope else 1
        self.set("logic_pid_kp", p * sign)
        self.set("logic_pid_ki", i * sign)
        self.set("logic_pid_kd", d * sign)

        if reset is not None:
            self.set("logic_pid_reset", reset)

    # def set_slow_pid(self, strength, slope, reset=None):
    #     sign = slope
    #     self.set("slow_chain_pid_ki", strength * sign)
    #
    #     if reset is not None:
    #         self.set("slow_chain_pid_reset", reset)

    def read_csr(self, key: str) -> int:
        if hasattr(self.acquisition, "csr"):
            return int(self.acquisition.csr.get(key))
        return int(self.acquisition.exposed_get_csr(key))


    def read_error_signal(self) -> int:
        """Return the latest error-signal sample from ``err_calc.error_signal`` CSR.

        The CSR is defined by ``ErrorSignalCalculator`` in
        ``gateware/logic/errorsignalcalculator_1.py`` and exposed in the map as
        ``err_calc_out_e``.
        """
        return self.read_csr("err_calc_out_e")

    def read_amplitude_signal(self) -> int:
        """Return the latest summed amplitude sample from the error calculator.

        The CSR is defined by ``ErrorSignalCalculator`` in
        ``gateware/logic/errorsignalcalculator_1.py`` and exposed in the map as
        ``err_calc_amplitude_signal_out``.
        """
        return self.read_csr("err_calc_amplitude_signal_out")

    def read_amplitude_signal_a(self) -> int:
        """Return the latest channel-A amplitude sample."""

        return self.read_csr("err_calc_amplitude_signal_a_out")

    def read_amplitude_signal_b(self) -> int:
        """Return the latest channel-B amplitude sample."""

        return self.read_csr("err_calc_amplitude_signal_b_out")

    def read_scan_tracker_fsm_state(self) -> int:
        """Return the current scan-tracking FSM state."""

        return self.read_csr("scan_tracker_fsm_state")

    def read_scan_tracker_time_command(self) -> int:
        """Return the latest scan-tracking time command output."""

        return self.read_csr("scan_tracker_time_command_out")

    def read_scan_tracker_status(self) -> dict[str, int]:
        """Return a snapshot of the scan-tracking controller status.

        This helper fetches the FSM state and the time-command output exposed by
        the PL-side ``ScanTrackingController`` CSRs (``fsm_state_status`` and
        ``time_command_out_status`` in ``gateware/logic/scan_tracking.py``),
        allowing PS services to monitor PL tracking behavior.
        """
        return {
            "fsm_state": self.read_scan_tracker_fsm_state(),
            "time_command_out": self.read_scan_tracker_time_command(),
        }

    def write_csr(self, key: str, value: int) -> None:
        if hasattr(self.acquisition, "csr"):
            self.acquisition.csr.set(key, int(value))
        else:
            self.acquisition.exposed_set_csr(key, int(value))

    def write_kalman_targets(
            self,
            x_target: int,
            pid_error_target: int,
            time_uncertainty: int,
            power_threshold: int,
    ) -> None:
        """Store Kalman-derived setpoints into the PL CSRs.

        ``kalman_targets_f_target_cmd`` is a legacy hardware name.  The value
        written to it is the signed Q10 PID error derived from the filtered
        timing deviation, not the Kalman time-rate state.
        """

        self.write_csr("kalman_targets_x_target_cmd", x_target)
        self.write_csr("kalman_targets_f_target_cmd", pid_error_target)
        self.write_csr("kalman_targets_t_target_cmd", time_uncertainty)
        self.write_csr("kalman_targets_power_threshold_target_cmd", power_threshold)


    def set(self, key, value):
        self.acquisition.exposed_set_csr(key, value)

    def set_iir(self, iir_name: str, b: list[float], a: list[float]) -> None:
        if self._iir_cache.get(iir_name) != (b, a):
            # as setting iir parameters takes some time, take care that we don't  do it
            # too often
            self.acquisition.exposed_set_iir_csr(iir_name, b, a)
            self._iir_cache[iir_name] = (b, a)


def twos_complement(num: int, N_bits: int) -> int:
    max_ = 1 << (N_bits - 1)
    full = 2 * max_
    if num < 0:
        num += full
    return num
