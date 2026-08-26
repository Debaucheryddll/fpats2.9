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

from migen import (
    ClockDomain,
    ClockDomainsRenamer,
    If,
    Instance,
    Module,
    Signal,
)
from migen.genlib.cdc import GrayCounter, GrayDecoder, MultiReg


class CRG(Module):
    def __init__(self, clk_adc, clk_ps, rst, diagnostic_pll_from_ps=False):
        # Migen's source-code name inference is not compatible with Python 3.12.
        # Explicit names preserve the original domains and make builds reproducible.
        self.clock_domains.cd_sys_quad = ClockDomain(
            "sys_quad", reset_less=True
        )
        self.clock_domains.cd_sys_double = ClockDomain(
            "sys_double", reset_less=True
        )
        self.clock_domains.cd_sys = ClockDomain("sys")
        self.clock_domains.cd_sys_slow = ClockDomain(
            "sys_slow", reset_less=True
        )
        self.clock_domains.cd_sys_ps = ClockDomain("sys_ps")
        # The ADC input clock exists before the main PLL has locked.  Keep a
        # small, reset-less domain on that raw clock so the PS-clocked
        # housekeeping block can distinguish "no ADC clock" from "PLL did not
        # lock" without touching any of the ADC-clocked system buses.
        self.clock_domains.cd_adc_raw = ClockDomain(
            "adc_raw", reset_less=True
        )
        self.comb += [self.cd_sys_ps.clk.eq(clk_ps), self.cd_sys_ps.rst.eq(rst)]

        clk_adci = Signal()
        clk_adcb = Signal()
        clk = Signal(6)
        clkb = Signal(6)
        clk_fb = Signal()
        clk_fbb = Signal()
        locked = Signal()
        self.specials += [
            Instance("IBUFGDS", i_I=clk_adc.p, i_IB=clk_adc.n, o_O=clk_adci),
            Instance("BUFG", i_I=clk_adci, o_O=clk_adcb),
        ]

        self.comb += self.cd_adc_raw.clk.eq(clk_adcb)

        # Export a robust raw-clock activity indication into the always-on PS
        # clock domain.  Sampling a divided counter bit avoids the aliasing
        # that would occur if two nominally 125 MHz clocks sampled each other
        # directly.
        raw_clock_counter = Signal(8)
        raw_clock_meta = Signal()
        raw_clock_sync = Signal()
        raw_clock_previous = Signal()
        raw_clock_activity_hold = Signal(8)
        self.adc_clock_active_ps = Signal()
        self.sync.adc_raw += raw_clock_counter.eq(raw_clock_counter + 1)
        self.sync.sys_ps += [
            raw_clock_meta.eq(raw_clock_counter[5]),
            raw_clock_sync.eq(raw_clock_meta),
            raw_clock_previous.eq(raw_clock_sync),
            If(
                raw_clock_sync != raw_clock_previous,
                raw_clock_activity_hold.eq(255),
            ).Elif(
                raw_clock_activity_hold != 0,
                raw_clock_activity_hold.eq(raw_clock_activity_hold - 1),
            ),
        ]
        self.comb += self.adc_clock_active_ps.eq(
            raw_clock_activity_hold != 0
        )

        # Measure the raw ADC input clock independently of the PLL.  A Gray
        # counter is used for the multi-bit clock-domain crossing so a sample
        # cannot combine bits from two different binary counter values.  The
        # PS domain records the number of ADC edges seen during exactly 2**20
        # FCLK0 cycles.  With both clocks at 125 MHz the expected result is
        # approximately 1_048_576 edges.
        adc_edge_counter_width = 24
        self.submodules.adc_edge_counter = ClockDomainsRenamer("adc_raw")(
            GrayCounter(adc_edge_counter_width)
        )
        self.comb += self.adc_edge_counter.ce.eq(1)

        adc_edge_gray_ps = Signal(adc_edge_counter_width)
        self.specials += MultiReg(
            self.adc_edge_counter.q,
            adc_edge_gray_ps,
            odomain="sys_ps",
        )
        self.submodules.adc_edge_decoder = ClockDomainsRenamer("sys_ps")(
            GrayDecoder(adc_edge_counter_width)
        )
        self.comb += self.adc_edge_decoder.i.eq(adc_edge_gray_ps)

        frequency_window_counter = Signal(20)
        previous_adc_edge_count = Signal(adc_edge_counter_width)
        self.adc_edges_per_window_ps = Signal(adc_edge_counter_width)
        self.adc_frequency_valid_ps = Signal()
        self.sync.sys_ps += If(
            frequency_window_counter == (2**20) - 1,
            frequency_window_counter.eq(0),
            self.adc_edges_per_window_ps.eq(
                self.adc_edge_decoder.o - previous_adc_edge_count
            ),
            previous_adc_edge_count.eq(self.adc_edge_decoder.o),
            self.adc_frequency_valid_ps.eq(1),
        ).Else(frequency_window_counter.eq(frequency_window_counter + 1))

        # PLLE2_BASE does not retry by itself if its input clock is unsettled
        # while the FPGA image is being configured.  The previous design tied
        # RST only to the PS fabric reset; a failed first lock therefore left
        # every ADC-clocked bus bridge permanently unable to acknowledge an
        # access.  Hold reset for 4096 PS clock cycles after configuration and
        # automatically pulse it again if LOCKED remains low for roughly
        # 2**20 PS clock cycles (~8.4 ms at 125 MHz).
        pll_reset_counter = Signal(12, reset=(2**12) - 1)
        pll_lock_timeout_counter = Signal(20)
        pll_locked_meta = Signal()
        self.pll_locked_ps = Signal()
        self.pll_reset_ps = Signal(reset=1)
        self.pll_ready_ps = Signal()
        self.sync.sys_ps += [
            pll_locked_meta.eq(locked),
            self.pll_locked_ps.eq(pll_locked_meta),
            If(
                self.pll_reset_ps,
                pll_lock_timeout_counter.eq(0),
                If(
                    pll_reset_counter == 0,
                    self.pll_reset_ps.eq(0),
                ).Else(pll_reset_counter.eq(pll_reset_counter - 1)),
            ).Elif(
                self.pll_locked_ps,
                pll_lock_timeout_counter.eq(0),
            ).Elif(
                pll_lock_timeout_counter == (2**20) - 1,
                self.pll_reset_ps.eq(1),
                pll_reset_counter.eq((2**12) - 1),
                pll_lock_timeout_counter.eq(0),
            ).Else(
                pll_lock_timeout_counter.eq(pll_lock_timeout_counter + 1)
            ),
        ]
        self.comb += self.pll_ready_ps.eq(
            self.pll_locked_ps & ~self.pll_reset_ps
        )

        pll_reset = Signal()
        self.comb += pll_reset.eq(rst | self.pll_reset_ps)
        # Diagnostic-only bypass: feed the PLL from the known-good 125 MHz PS
        # FCLK0 instead of the ADC CLKOUT pins.  The default remains the real
        # ADC clock.  If the downstream MMIO banks recover with this bypass,
        # the fault is upstream of the PLL on the ADC clock input path.
        pll_input_clk = clk_ps if diagnostic_pll_from_ps else clk_adcb
        self.specials += [
            Instance(
                "PLLE2_BASE",
                p_BANDWIDTH="OPTIMIZED",
                p_DIVCLK_DIVIDE=1,
                p_CLKFBOUT_PHASE=0.0,
                p_CLKFBOUT_MULT=8,
                p_CLKIN1_PERIOD=8.0,
                p_REF_JITTER1=0.01,
                p_STARTUP_WAIT="FALSE",
                i_CLKIN1=pll_input_clk,
                i_PWRDWN=0,
                i_RST=pll_reset,
                i_CLKFBIN=clk_fbb,
                o_CLKFBOUT=clk_fb,
                p_CLKOUT0_DIVIDE=2,
                p_CLKOUT0_PHASE=0.0,
                p_CLKOUT0_DUTY_CYCLE=0.5,
                o_CLKOUT0=clk[0],
                p_CLKOUT1_DIVIDE=4,
                p_CLKOUT1_PHASE=0.0,
                p_CLKOUT1_DUTY_CYCLE=0.5,
                o_CLKOUT1=clk[1],
                p_CLKOUT2_DIVIDE=8,
                p_CLKOUT2_PHASE=0.0,
                p_CLKOUT2_DUTY_CYCLE=0.5,
                o_CLKOUT2=clk[2],
                p_CLKOUT3_DIVIDE=120,
                p_CLKOUT3_PHASE=0.0,
                p_CLKOUT3_DUTY_CYCLE=0.5,
                o_CLKOUT3=clk[3],
                p_CLKOUT4_DIVIDE=4,
                p_CLKOUT4_PHASE=0.0,
                p_CLKOUT4_DUTY_CYCLE=0.5,
                o_CLKOUT4=clk[4],
                p_CLKOUT5_DIVIDE=4,
                p_CLKOUT5_PHASE=0.0,
                p_CLKOUT5_DUTY_CYCLE=0.5,
                o_CLKOUT5=clk[5],
                o_LOCKED=locked,
            )
        ]
        self.specials += Instance("BUFG", i_I=clk_fb, o_O=clk_fbb)
        for i, o, d in zip(
            clk,
            clkb,
            [self.cd_sys_quad, self.cd_sys_double, self.cd_sys, self.cd_sys_slow],
        ):
            self.specials += Instance("BUFG", i_I=i, o_O=d.clk)
        self.specials += Instance(
            "FD", p_INIT=1, i_D=~locked, i_C=self.cd_sys.clk, o_Q=self.cd_sys.rst
        )
