#
# 误差信号计算器模块
# 计算定点归一化幅值误差
from migen import If, Module, Signal
from misoc.interconnect.csr import AutoCSR, CSRStatus, CSRStorage

# --- [导入依赖] ---
from gateware.logic.cordic import Cordic
from gateware.logic.divider_1 import PipelinedFloatDivider

CORDIC_CIRCULAR_GAIN = 1.646760258121
ERROR_AMPLITUDE_THRESHOLD_COUNTS = 3
ERROR_AMPLITUDE_RELEASE_COUNTS = 2
AMPLITUDE_GAIN_FRACTIONAL_BITS = 12
MAIN_PULSE_THRESHOLD_COUNTS = 200
MAIN_PULSE_WINDOW_CYCLES = 2000
MAIN_PULSE_WINDOW_COUNTER_WIDTH = 17
# FastChain's IQ demodulator is also a circular CORDIC. Its I/Q outputs
# therefore retain the gain G. Use 1/G as the base magnitude gain so the
# public amplitude CSRs represent ADC-equivalent counts.
DEMOD_CORDIC_COMPENSATION_RAW = round(
    (1 << AMPLITUDE_GAIN_FRACTIONAL_BITS) / CORDIC_CIRCULAR_GAIN
)


def amplitude_counts_to_cordic_raw(counts, fractional_bits):
    """Convert restored input-scale amplitude counts to the FPGA CORDIC scale."""
    return round(counts * (1 << fractional_bits) * CORDIC_CIRCULAR_GAIN / 4)


class ErrorSignalCalculator(Module, AutoCSR):
    """
    计算 E = (|V1| - |V2|) / (|V1| + |V2|) [cite: 1-7, 1657]
    """

    def __init__(self, width=25, fractional_bits=10):
        GAIN_WIDTH = 16
        GAIN_FRACTIONAL_BITS = AMPLITUDE_GAIN_FRACTIONAL_BITS

        # --- 1. 定义输入/输出 ---
        self.i_a = Signal((width, True))
        self.q_a = Signal((width, True))
        self.i_b = Signal((width, True))
        self.q_b = Signal((width, True))
        self.out_e = Signal((width, True))  # 最终的误差信号 E
        self.amplitude_signal_out = Signal(width, name="amplitude_signal_out")
        self.amplitude_signal_a_out = Signal(width, name="amplitude_signal_a_out")
        self.amplitude_signal_b_out = Signal(width, name="amplitude_signal_b_out")

        self.signal_in = []
        self.signal_out = [
            self.out_e,
            self.amplitude_signal_out,
            self.amplitude_signal_a_out,
            self.amplitude_signal_b_out,
        ]
        self.state_in = []
        self.state_out = []

        # --- 为 PS 创建只读寄存器 ---
        self.csr_out_e = CSRStatus(width, name="out_e")
        self.csr_amplitude_signal_out = CSRStatus(
            width, name="amplitude_signal_out"
        )
        self.csr_amplitude_signal_a_out = CSRStatus(
            width, name="amplitude_signal_a_out"
        )
        self.csr_amplitude_signal_b_out = CSRStatus(
            width, name="amplitude_signal_b_out"
        )
        self.csr_amplitude_gain_a = CSRStorage(
            GAIN_WIDTH,
            reset=DEMOD_CORDIC_COMPENSATION_RAW,
            name="amplitude_gain_a",
        )
        self.csr_amplitude_gain_b = CSRStorage(
            GAIN_WIDTH,
            reset=DEMOD_CORDIC_COMPENSATION_RAW,
            name="amplitude_gain_b",
        )
        self.csr_main_pulse_threshold = CSRStorage(
            width - 1,
            reset=amplitude_counts_to_cordic_raw(
                MAIN_PULSE_THRESHOLD_COUNTS, fractional_bits
            ),
            name="main_pulse_threshold",
        )
        self.csr_main_pulse_window_cycles = CSRStorage(
            MAIN_PULSE_WINDOW_COUNTER_WIDTH,
            reset=MAIN_PULSE_WINDOW_CYCLES,
            name="main_pulse_window_cycles",
        )
        # --- 2. CORDIC 幅值计算 ---
        # I/Q 在进入 CORDIC 前统一右移两位。即使 I 和 Q 都达到 25 位
        # 有符号满量程，向量幅值经过 CORDIC 固有增益后也不会溢出。
        CORDIC_INPUT_SHIFT = 2

        self.submodules.cordic_a = Cordic(
            width=width,
            stages=width,
            guard=1,
            eval_mode="pipelined",
            cordic_mode="vector",
            func_mode="circular",
        )
        self.submodules.cordic_b = Cordic(
            width=width,
            stages=width,
            guard=1,
            eval_mode="pipelined",
            cordic_mode="vector",
            func_mode="circular",
        )

        amplitude_a_raw = Signal(width)
        amplitude_b_raw = Signal(width)

        self.comb += [
            self.cordic_a.xi.eq(self.i_a >> CORDIC_INPUT_SHIFT),
            self.cordic_a.yi.eq(self.q_a >> CORDIC_INPUT_SHIFT),
            self.cordic_a.zi.eq(0),
            self.cordic_b.xi.eq(self.i_b >> CORDIC_INPUT_SHIFT),
            self.cordic_b.yi.eq(self.q_b >> CORDIC_INPUT_SHIFT),
            self.cordic_b.zi.eq(0),
            # xo = G/4 * sqrt(I^2 + Q^2)。A/B 共用的 G/4 会在
            # (A-B)/(A+B) 中约掉，因此不需要额外校正 CORDIC 固有增益。
            amplitude_a_raw.eq(self.cordic_a.xo),
            amplitude_b_raw.eq(self.cordic_b.xo),
        ]

        # --- 3. Apply independent Q4.12 amplitude gains ---
        # A 25-bit magnitude multiplied by a 16-bit gain produces a full
        # 41-bit result. The registered products form a dedicated multiplier
        # pipeline stage. After shifting away 12 fractional bits, any nonzero
        # bits above the 25-bit output range cause saturation.
        gain_product_width = width + GAIN_WIDTH
        gain_scaled_width = gain_product_width - GAIN_FRACTIONAL_BITS
        amplitude_a_product = Signal(gain_product_width)
        amplitude_b_product = Signal(gain_product_width)
        amplitude_a_scaled = Signal(gain_scaled_width)
        amplitude_b_scaled = Signal(gain_scaled_width)
        amplitude_a_corrected = Signal(width)
        amplitude_b_corrected = Signal(width)
        amplitude_a_for_error = Signal(width)
        amplitude_b_for_error = Signal(width)

        self.sync += [
            amplitude_a_product.eq(
                amplitude_a_raw * self.csr_amplitude_gain_a.storage
            ),
            amplitude_b_product.eq(
                amplitude_b_raw * self.csr_amplitude_gain_b.storage
            ),
        ]
        self.comb += [
            amplitude_a_scaled.eq(
                amplitude_a_product >> GAIN_FRACTIONAL_BITS
            ),
            amplitude_b_scaled.eq(
                amplitude_b_product >> GAIN_FRACTIONAL_BITS
            ),
            If(
                amplitude_a_scaled[width:] != 0,
                amplitude_a_corrected.eq((1 << width) - 1),
            ).Else(
                amplitude_a_corrected.eq(amplitude_a_scaled[:width]),
            ),
            If(
                amplitude_b_scaled[width:] != 0,
                amplitude_b_corrected.eq((1 << width) - 1),
            ).Else(
                amplitude_b_corrected.eq(amplitude_b_scaled[:width]),
            ),
        ]
        # Isolate the error/divider path from the gain-product scaling and
        # saturation muxes.  Without this stage, the registered DSP product
        # could feed those muxes, both magnitude comparisons and the out_e
        # control path in one 8 ns clock period.
        self.sync += [
            amplitude_a_for_error.eq(amplitude_a_corrected),
            amplitude_b_for_error.eq(amplitude_b_corrected),
        ]

        # --- 4. 计算分子和分母 ---
        numerator = Signal((width, True))
        denominator = Signal(width)
        denominator_wide = Signal(width + 1)
        amplitude_a_signed = Signal((width, True))
        amplitude_b_signed = Signal((width, True))

        DENOMINATOR_THRESHOLD = 4
        safe_to_divide = Signal()
        self.error_input_valid = Signal(name="error_input_valid")
        error_limit = Signal((width, True))
        main_pulse_above_threshold = Signal()
        main_pulse_above_threshold_d = Signal()
        main_pulse_trigger = Signal()
        main_pulse_window_counter = Signal(MAIN_PULSE_WINDOW_COUNTER_WIDTH)
        main_pulse_window_active = Signal()
        main_pulse_total_registered = Signal(width)

        self.comb += [
            amplitude_a_signed.eq(amplitude_a_for_error),
            amplitude_b_signed.eq(amplitude_b_for_error),
            error_limit.eq(1 << fractional_bits),
            numerator.eq(amplitude_a_signed - amplitude_b_signed),
            denominator_wide.eq(amplitude_a_for_error + amplitude_b_for_error),
            main_pulse_above_threshold.eq(
                main_pulse_total_registered
                >= self.csr_main_pulse_threshold.storage
            ),
            main_pulse_trigger.eq(
                main_pulse_above_threshold & ~main_pulse_above_threshold_d
            ),
            main_pulse_window_active.eq(
                main_pulse_trigger | (main_pulse_window_counter != 0)
            ),
            self.error_input_valid.eq(main_pulse_window_active),
            safe_to_divide.eq(
                (denominator > DENOMINATOR_THRESHOLD)
                & main_pulse_window_active
            ),
        ]
        self.comb += [
            If(
                denominator_wide[width],
                denominator.eq((1 << width) - 1),
            ).Else(
                denominator.eq(denominator_wide[:width]),
            )
        ]

        # Detect a rising crossing of the configurable high threshold and open
        # a causal window from that crossing. The registered A+B value keeps
        # the threshold comparator off the magnitude/divider critical path.
        self.sync += [
            main_pulse_total_registered.eq(denominator),
            main_pulse_above_threshold_d.eq(main_pulse_above_threshold),
            If(
                main_pulse_trigger,
                If(
                    self.csr_main_pulse_window_cycles.storage > 0,
                    main_pulse_window_counter.eq(
                        self.csr_main_pulse_window_cycles.storage - 1
                    ),
                ).Else(main_pulse_window_counter.eq(0)),
            ).Elif(
                main_pulse_window_counter != 0,
                main_pulse_window_counter.eq(main_pulse_window_counter - 1),
            ),
        ]

        # --- 4. 实例化定点数除法器 ---
        self.submodules.divider = PipelinedFloatDivider(
            width_num=width,
            width_den=width,
            fractional_bits=fractional_bits
        )

        # --- 5. 连接除法器 ---
        # 让除法器在 “分母足够大” 时持续工作（每拍都可以发起一次，流水线会连续出结果）
        start_en = Signal()
        self.comb += start_en.eq(safe_to_divide)

        self.comb += [
            self.divider.start.eq(start_en),
            self.divider.num.eq(numerator),
            self.divider.den.eq(denominator),
        ]

        # --- 6. 获取最终输出 ---
        # done is the validity marker delayed through the complete divider
        # pipeline. Only transactions accepted during the causal main-pulse
        # window can assert it, so the quotient and its validity are aligned.
        # Outside those valid result cycles Stage 12 drives the error to zero.
        limited_quotient = Signal((width, True))
        self.comb += [
            If(
                self.divider.quotient > error_limit,
                limited_quotient.eq(error_limit),
            ).Elif(
                self.divider.quotient < -error_limit,
                limited_quotient.eq(-error_limit),
            ).Else(
                limited_quotient.eq(self.divider.quotient),
            )
        ]
        self.sync += [
            If(
                self.divider.done,
                self.out_e.eq(limited_quotient),
            ).Else(self.out_e.eq(0))
        ]

        # Publish the instantaneous gain-corrected CORDIC magnitudes.  The
        # former first-order smoother hid real amplitude changes and placed a
        # subtract/shift/add/saturate feedback chain in a single 8 ns cycle.
        # Removing it makes the Scope, scalar status and scan power gate all
        # observe the same current A/B magnitudes used by the error path.
        amplitude_a_instantaneous = amplitude_a_corrected
        amplitude_b_instantaneous = amplitude_b_corrected
        amplitude_filtered_wide = Signal(width + 1)
        amplitude_filtered = Signal(width)

        self.comb += [
            amplitude_filtered_wide.eq(
                amplitude_a_instantaneous + amplitude_b_instantaneous
            ),
            If(
                amplitude_filtered_wide[width],
                amplitude_filtered.eq((1 << width) - 1),
            ).Else(
                amplitude_filtered.eq(amplitude_filtered_wide[:width]),
            ),
        ]
        self.comb += [
            # 将最终的 E 连接到 PS
            self.csr_out_e.status.eq(self.out_e),
            self.csr_amplitude_signal_out.status.eq(amplitude_filtered),
            self.csr_amplitude_signal_a_out.status.eq(amplitude_a_instantaneous),
            self.csr_amplitude_signal_b_out.status.eq(amplitude_b_instantaneous),
            self.amplitude_signal_out.eq(amplitude_filtered),
            self.amplitude_signal_a_out.eq(amplitude_a_instantaneous),
            self.amplitude_signal_b_out.eq(amplitude_b_instantaneous),
        ]
