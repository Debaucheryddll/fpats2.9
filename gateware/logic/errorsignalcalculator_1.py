#
# 误差信号计算器模块
# 计算定点归一化幅值误差
from math import ceil

from migen import If, Module, Signal
from misoc.interconnect.csr import AutoCSR, CSRStatus, CSRStorage

# --- [导入依赖] ---
from gateware.logic.cordic import Cordic
from gateware.logic.divider_1 import PipelinedFloatDivider

CORDIC_CIRCULAR_GAIN = 1.646760258121
AMPLITUDE_COUNTS_PER_VOLT = 2788.491911042814
ERROR_AMPLITUDE_THRESHOLD_VOLTS = 0.001


def amplitude_voltage_to_cordic_raw(volts, fractional_bits):
    """Convert a calibrated voltage magnitude to the FPGA CORDIC scale."""

    restored_counts = volts * AMPLITUDE_COUNTS_PER_VOLT
    return ceil(
        restored_counts * (1 << fractional_bits) * CORDIC_CIRCULAR_GAIN / 4
    )


class ErrorSignalCalculator(Module, AutoCSR):
    """
    计算 E = (|V1| - |V2|) / (|V1| + |V2|) [cite: 1-7, 1657]
    """

    def __init__(self, width=25, fractional_bits=10):
        GAIN_WIDTH = 16
        GAIN_FRACTIONAL_BITS = 12
        UNITY_GAIN = 1 << GAIN_FRACTIONAL_BITS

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
        self.signal_out = [self.out_e, self.amplitude_signal_out]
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
            GAIN_WIDTH, reset=UNITY_GAIN, name="amplitude_gain_a"
        )
        self.csr_amplitude_gain_b = CSRStorage(
            GAIN_WIDTH, reset=UNITY_GAIN, name="amplitude_gain_b"
        )
        # --- 2. CORDIC 幅值计算 ---
        # I/Q 在进入 CORDIC 前统一右移两位。即使 I 和 Q 都达到 25 位
        # 有符号满量程，向量幅值经过 CORDIC 固有增益后也不会溢出。
        CORDIC_INPUT_SHIFT = 2

        self.submodules.cordic_a = Cordic(
            width=width,
            stages=width,
            guard=2,
            eval_mode="pipelined",
            cordic_mode="vector",
            func_mode="circular",
        )
        self.submodules.cordic_b = Cordic(
            width=width,
            stages=width,
            guard=2,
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

        # --- 4. 计算分子和分母 ---
        numerator = Signal((width, True))
        denominator = Signal(width)
        denominator_wide = Signal(width + 1)
        amplitude_a_signed = Signal((width, True))
        amplitude_b_signed = Signal((width, True))

        DENOMINATOR_THRESHOLD = 4
        error_amplitude_threshold_raw = amplitude_voltage_to_cordic_raw(
            ERROR_AMPLITUDE_THRESHOLD_VOLTS, fractional_bits
        )
        self.error_amplitude_threshold_raw = error_amplitude_threshold_raw
        amplitudes_above_threshold = Signal()
        safe_to_divide = Signal()
        error_limit = Signal((width, True))

        self.comb += [
            amplitude_a_signed.eq(amplitude_a_corrected),
            amplitude_b_signed.eq(amplitude_b_corrected),
            error_limit.eq(1 << fractional_bits),
            numerator.eq(amplitude_a_signed - amplitude_b_signed),
            denominator_wide.eq(amplitude_a_corrected + amplitude_b_corrected),
            amplitudes_above_threshold.eq(
                (amplitude_a_corrected >= error_amplitude_threshold_raw)
                & (amplitude_b_corrected >= error_amplitude_threshold_raw)
            ),
            # A、B 两路都超过幅值门限且分母有效时，才允许除法。
            safe_to_divide.eq(
                amplitudes_above_threshold
                & (denominator > DENOMINATOR_THRESHOLD)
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
        # done 是单周期脉冲：有新结果就更新 out_e
        # 当分母太小且流水线空闲时，把 out_e 清零（可选逻辑，保持你原有行为）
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
                ~amplitudes_above_threshold,
                self.out_e.eq(0),
            ).Elif(
                self.divider.done,
                self.out_e.eq(limited_quotient),
            ).Elif(~safe_to_divide & ~self.divider.busy, self.out_e.eq(0))
        ]

        AMPLITUDE_SMOOTH_SHIFT = 3

        def smooth_amplitude(source):
            filtered = Signal(width)
            source_pipe = Signal(width)
            source_signed = Signal((width + 1, True))
            filtered_signed = Signal((width + 1, True))
            delta = Signal((width + 1, True))
            raw_step = Signal((width + 1, True))
            step = Signal((width + 1, True))
            next_value = Signal((width + 1, True))
            filtered_next = Signal(width)

            self.comb += [
                source_signed.eq(source_pipe),
                filtered_signed.eq(filtered),
                delta.eq(source_signed - filtered_signed),
                raw_step.eq(delta >> AMPLITUDE_SMOOTH_SHIFT),
                If(
                    raw_step == 0,
                    If(delta > 0, step.eq(1))
                    .Elif(delta < 0, step.eq(-1))
                    .Else(step.eq(0)),
                ).Else(
                    step.eq(raw_step),
                ),
                next_value.eq(filtered_signed + step),
                If(
                    next_value < 0,
                    filtered_next.eq(0),
                ).Elif(
                    next_value > ((1 << width) - 1),
                    filtered_next.eq((1 << width) - 1),
                ).Else(
                    filtered_next.eq(next_value[:width]),
                ),
            ]
            self.sync += [
                source_pipe.eq(source),
                filtered.eq(filtered_next),
            ]
            return filtered

        amplitude_a_filtered = smooth_amplitude(amplitude_a_corrected)
        amplitude_b_filtered = smooth_amplitude(amplitude_b_corrected)
        amplitude_filtered_wide = Signal(width + 1)
        amplitude_filtered = Signal(width)

        self.comb += [
            amplitude_filtered_wide.eq(
                amplitude_a_filtered + amplitude_b_filtered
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
            self.csr_amplitude_signal_a_out.status.eq(amplitude_a_filtered),
            self.csr_amplitude_signal_b_out.status.eq(amplitude_b_filtered),
            self.amplitude_signal_out.eq(amplitude_filtered),
            self.amplitude_signal_a_out.eq(amplitude_a_filtered),
            self.amplitude_signal_b_out.eq(amplitude_b_filtered),
        ]
