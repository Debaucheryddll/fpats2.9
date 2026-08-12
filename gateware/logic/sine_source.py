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

from math import pi, sin

from migen import Array, Constant, Module, Signal
from misoc.interconnect.csr import AutoCSR, CSRStorage

class SineSource(Module, AutoCSR):
    def __init__(
        self,
        width=14,
        phase_bits=32,
        lut_bits=10,
        clk_freq=125_000_000,
        sine_freq=10_000,
        am_freq=0,
        amplitude_scale=0.5,
        amplitude_reset=None,
        use_am_modulation=True,
    ):
        use_am_modulation = bool(use_am_modulation)
        phase_inc = int(round(sine_freq * (1 << phase_bits) / clk_freq))
        am_phase_inc = int(round(am_freq * (1 << phase_bits) / clk_freq))
        max_amplitude = (1 << (width - 1)) - 1
        if amplitude_reset is None:
            amplitude_scale = max(0.0, min(1.0, float(amplitude_scale)))
            amplitude = int(round(max_amplitude * amplitude_scale))
        else:
            amplitude = max(0, min(max_amplitude, int(amplitude_reset)))
        table_size = 1 << lut_bits

        lut = Array(
            Constant(
                int(round(max_amplitude * sin(2 * pi * idx / table_size))),
                (width, True),
            )
            for idx in range(table_size)
        )

        self.output = Signal((width, True))

        self.phase_inc = CSRStorage(phase_bits, reset=phase_inc, name="phase_inc")
        self.amplitude = CSRStorage(width, reset=amplitude, name="amplitude")
        self.am_phase_inc = CSRStorage(phase_bits, reset=am_phase_inc, name="am_phase_inc")
        self.am_amplitude = CSRStorage(width, reset=0, name="am_amplitude")
        self.pid_amplitude = CSRStorage(width, reset=0, name="pid_amplitude")
        self.pid_amplitude_input = Signal((width, True))


        phase = Signal(phase_bits)
        am_phase = Signal(phase_bits)
        index = Signal(lut_bits)
        am_index = Signal(lut_bits)

        base_s1 = Signal((width, True))
        base_s2 = Signal((width, True))
        base_s3 = Signal((width, True))
        base_s4 = Signal((width, True))
        base_s5 = Signal((width, True))
        am_base_s1 = Signal((width, True))
        am_base_s2 = Signal((width, True))
        am_base_s3 = Signal((width, True))

        amplitude_s1 = Signal((width + 1, True))
        amplitude_s2 = Signal((width + 1, True))
        amplitude_s3 = Signal((width + 1, True))
        amplitude_s4 = Signal((width + 1, True))
        am_amplitude_s1 = Signal((width, True))
        am_amplitude_s2 = Signal((width, True))
        pid_input_s1 = Signal((width, True))
        pid_amplitude_s1 = Signal((width, True))

        pid_product_s2 = Signal((width * 2, True))
        pid_scaled_s3 = Signal((width, True))
        am_mod_depth_s3 = Signal((width + 2, True))
        am_product_s4 = Signal((width * 2 + 2, True))
        am_scaled_s5 = Signal((width, True))
        envelope_s5 = Signal((width + 1, True))
        product_s6 = Signal((width * 2 + 1, True))

        if use_am_modulation:
            self.sync += [
                phase.eq(phase + self.phase_inc.storage),
                am_phase.eq(am_phase + self.am_phase_inc.storage),
                base_s1.eq(lut[index]),
                am_base_s1.eq(lut[am_index]),
                amplitude_s1.eq(self.amplitude.storage),
                am_amplitude_s1.eq(self.am_amplitude.storage),
                pid_input_s1.eq(self.pid_amplitude_input),
                pid_amplitude_s1.eq(self.pid_amplitude.storage),

                base_s2.eq(base_s1),
                am_base_s2.eq(am_base_s1),
                amplitude_s2.eq(amplitude_s1),
                am_amplitude_s2.eq(am_amplitude_s1),
                pid_product_s2.eq(pid_input_s1 * pid_amplitude_s1),

                base_s3.eq(base_s2),
                amplitude_s3.eq(amplitude_s2),
                am_base_s3.eq(am_base_s2),
                pid_scaled_s3.eq(pid_product_s2 >> (width - 1)),
                am_mod_depth_s3.eq(am_amplitude_s2 - (pid_product_s2 >> (width - 1))),

                base_s4.eq(base_s3),
                amplitude_s4.eq(amplitude_s3),
                am_product_s4.eq(am_base_s3 * am_mod_depth_s3),

                base_s5.eq(base_s4),
                am_scaled_s5.eq(am_product_s4 >> (width - 1)),
                envelope_s5.eq(amplitude_s4 + (am_product_s4 >> (width - 1))),

                product_s6.eq(base_s5 * envelope_s5),
                self.output.eq(product_s6 >> (width - 1)),
            ]
            self.comb += [
                index.eq(phase[phase_bits - lut_bits:]),
                am_index.eq(am_phase[phase_bits - lut_bits:]),
            ]
        else:
            self.sync += [
                phase.eq(phase + self.phase_inc.storage),
                base_s1.eq(lut[index]),
                amplitude_s1.eq(self.amplitude.storage),
                pid_input_s1.eq(self.pid_amplitude_input),
                pid_amplitude_s1.eq(self.pid_amplitude.storage),

                base_s2.eq(base_s1),
                amplitude_s2.eq(amplitude_s1),
                pid_product_s2.eq(pid_input_s1 * pid_amplitude_s1),

                base_s3.eq(base_s2),
                amplitude_s3.eq(amplitude_s2),
                pid_scaled_s3.eq(pid_product_s2 >> (width - 1)),
                envelope_s5.eq(amplitude_s2 + (pid_product_s2 >> (width - 1))),

                product_s6.eq(base_s3 * envelope_s5),
                self.output.eq(product_s6 >> (width - 1)),
            ]
            self.comb += [
                index.eq(phase[phase_bits - lut_bits:]),
            ]
