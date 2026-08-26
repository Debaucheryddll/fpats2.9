from migen import Module, Signal, Cat, If
from misoc.interconnect.csr import AutoCSR, CSRStorage

class KalmanTargets(Module, AutoCSR):
    """
    用于接收 PS-side Kalman/标定结果的寄存器组。

    x_target_cmd: time offset estimate in integer fs for scan tracking.
    f_target_cmd: Legacy CSR name for the Kalman-filtered timing deviation
        mapped back to a signed normalized discriminator error E in Q10.  It
        is the PID error command; it is not the Kalman time-rate state x[1].
    t_target_cmd: one-sigma time uncertainty in integer fs for scan tracking.
    power_threshold_target_cmd: CORDIC magnitude threshold for acquisition/fade logic.
    """
    def __init__(self, width=25):
        # 目标 1: 最优时间偏移估计 X(t)
        self.x_target_cmd = CSRStorage(
            width, name="x_target_cmd"
        )
        # 目标 2: 给 PID 使用的等效归一化误差信号 E。保留 f_target_cmd
        # 这个旧名称以避免破坏现有 csrmap 和客户端；其物理意义不是频率状态。
        self.f_target_cmd = CSRStorage(
            width, name="f_target_cmd"
        )
        # 目标 3: 对估计的不确定度
        self.t_target_cmd = CSRStorage(
            width, name="t_target_cmd"
        )
        # 目标 4： 功率阈值
        self.power_threshold_target_cmd = CSRStorage(
            width,name="power_threshold_target_cmd"
        )
