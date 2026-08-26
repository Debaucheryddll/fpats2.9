# 文件名: linien_server/kalman_filter.py (最终版：三阶 + 动态R)

import logging

import numpy as np

from linien_server.tracking.logging_utils import RepeatedEventLogger

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class KalmanFilterTimeFrequency:
    """
    三状态 timing-domain Kalman filter for FPATS tracking.

    State vector:
        x = [time_offset_fs, time_rate_fs_per_s, time_drift_fs_per_s2]^T
    Measurement:
        z = measured time_offset_fs from the calibrated A/B discriminator.
    """

    def __init__(self, dt: float,
                 process_noise_std_t: float,
                 process_noise_std_f: float,
                 process_noise_std_drift: float,
                 base_measurement_noise_std: float,
                 fade_measurement_noise_std: float,
                 power_threshold: float,
                 initial_state: np.ndarray = np.zeros((3, 1)),
                 initial_covariance_diag: tuple[float, float, float] = (4.0, 25.0, 2500.0)):

        if dt <= 0:
            raise ValueError("dt 必须是正数")
        if base_measurement_noise_std <= 0:
            raise ValueError("base_measurement_noise_std 必须是正数")
        if fade_measurement_noise_std <= base_measurement_noise_std:
            logger.warning("衰落噪声应大于基础噪声")

        self.dt = dt
        self.power_threshold = power_threshold

        # --- 状态向量 (3x1) ---
        self.x = np.asarray(initial_state).reshape(3, 1)

        # --- 状态转移矩阵 F (3x3) ---
        self.F = np.array([[1.0, self.dt, 0.5 * self.dt ** 2],
                           [0.0, 1.0, self.dt],
                           [0.0, 0.0, 1.0]])

        # --- 测量矩阵 H (1x3) ---
        self.H = np.array([[1.0, 0.0, 0.0]])

        # --- 过程噪声协方差矩阵 Q (3x3) ---
        q_drift_var = process_noise_std_drift ** 2
        q_f_var = process_noise_std_f ** 2
        q_t_var = process_noise_std_t ** 2

        Q_drift = np.array([
            [q_drift_var * (dt ** 5) / 20.0, q_drift_var * (dt ** 4) / 8.0, q_drift_var * (dt ** 3) / 6.0],
            [q_drift_var * (dt ** 4) / 8.0, q_drift_var * (dt ** 3) / 3.0, q_drift_var * (dt ** 2) / 2.0],
            [q_drift_var * (dt ** 3) / 6.0, q_drift_var * (dt ** 2) / 2.0, q_drift_var * (dt ** 1) / 1.0]
        ])
        Q_freq = np.array([
            [q_f_var * (dt ** 3) / 3.0, q_f_var * (dt ** 2) / 2.0, 0],
            [q_f_var * (dt ** 2) / 2.0, q_f_var * (dt ** 1) / 1.0, 0],
            [0, 0, 0]
        ])
        Q_time = np.diag([q_t_var * dt, 0, 0])
        self.Q = Q_drift + Q_freq + Q_time

        # --- (修改) 存储两种测量噪声 ---
        self.R_base = np.array([[base_measurement_noise_std ** 2]])
        self.R_fade = np.array([[fade_measurement_noise_std ** 2]])

        # --- 状态协方差矩阵 P (3x3) ---
        if len(initial_covariance_diag) != 3 or any(p < 0 for p in initial_covariance_diag):
            raise ValueError("initial_covariance_diag 必须包含三个非负数")
        self.P = np.diag(initial_covariance_diag)

        self.measurement_mode: str | None = None
        self.last_residual: float | None = None
        self.last_measurement_variance: float | None = None
        self.last_innovation_variance: float | None = None
        self._event_logger = RepeatedEventLogger(logger)

        logger.info(
            "三维卡尔曼滤波器(动态R)初始化完成: dt=%s s, "
            "PowerThreshold=%s",
            self.dt,
            self.power_threshold,
        )

    def select_measurement_mode(self, power_level: float) -> str:
        """Return the GUI/logging measurement mode for the current amplitude."""

        if power_level < self.power_threshold:
            return "fade"
        return "normal"

    def set_measurement_mode_for_power(self, power_level: float) -> str:
        """Update the displayed mode without forcing a measurement update."""

        measurement_mode = self.select_measurement_mode(power_level)
        if measurement_mode != self.measurement_mode:
            logger.info(
                "Kalman娴嬮噺妯″紡鍒囨崲: %s -> %s "
                "(amplitude_counts=%s, threshold_counts=%s)",
                self.measurement_mode or "uninitialized",
                measurement_mode,
                power_level,
                self.power_threshold,
            )
            self.measurement_mode = measurement_mode
        return measurement_mode

    def predict(self) -> np.ndarray:
        """
        卡尔曼滤波器预测步骤 (三维)。
        """
        self.P = self.F @ self.P @ self.F.T + self.Q
        self.x = self.F @ self.x
        return self.x

    def predict_fade_hold(
        self,
        velocity_decay: float = 0.95,
        drift_decay: float = 0.80,
        hold_process_noise_std_t: float = 0.05,
        max_velocity: float = 100.0,
    ) -> np.ndarray:
        """Damped prediction used when the optical amplitude is too low.

        In hard fade the current timing observation is not trustworthy enough for
        an update. A full third-order free prediction can therefore let the
        rate/drift states drive ``x[0]`` far outside the calibrated timing range.
        This hold prediction keeps the last credible timing estimate, damps the
        velocity/drift states, and inflates only the timing uncertainty slowly.
        """

        velocity_decay = float(np.clip(velocity_decay, 0.0, 1.0))
        drift_decay = float(np.clip(drift_decay, 0.0, 1.0))
        hold_process_noise_std_t = max(0.0, float(hold_process_noise_std_t))
        max_velocity = max(0.0, float(max_velocity))

        velocity = float(np.clip(self.x[1, 0], -max_velocity, max_velocity))
        allow_position_extrapolation = max_velocity > 0.0

        if allow_position_extrapolation:
            self.x[0, 0] = self.x[0, 0] + velocity * self.dt
        self.x[1, 0] = self.x[1, 0] * velocity_decay
        self.x[2, 0] = self.x[2, 0] * drift_decay

        transition = np.array(
            [
                [1.0, self.dt if allow_position_extrapolation else 0.0, 0.0],
                [0.0, velocity_decay, 0.0],
                [0.0, 0.0, drift_decay],
            ]
        )
        q_hold = hold_process_noise_std_t ** 2 * self.dt
        self.P = transition @ self.P @ transition.T + np.diag([q_hold, 0.0, 0.0])
        self.P = (self.P + self.P.T) / 2.0

        return self.x

    def update(self, z: float, power_level: float) -> np.ndarray:
        """
        (修改) 卡尔曼滤波器更新步骤 (三维)。
        使用动态 R 来处理信号衰落，而不是跳过更新。
        """

        # --- (关键修改) 动态 R 逻辑 ---
        if power_level < self.power_threshold:
            # 功率低：使用极大的测量噪声 R_fade
            current_R = self.R_fade
            measurement_mode = "fade"
        else:
            # 功率高：使用基础测量噪声 R_base
            current_R = self.R_base
            measurement_mode = "normal"
        if measurement_mode != self.measurement_mode:
            logger.info(
                "Kalman测量模式切换: %s -> %s "
                "(amplitude_counts=%s, threshold_counts=%s)",
                self.measurement_mode or "uninitialized",
                measurement_mode,
                power_level,
                self.power_threshold,
            )
            self.measurement_mode = measurement_mode
        # ---------------------------

        # --- 标准三维更新 ---
        # S = H * P_k^- * H^T + current_R
        S = self.H @ self.P @ self.H.T + current_R
        try:
            # K = P_k^- * H^T * S^{-1} (K 是 3x1)
            K = self.P @ self.H.T @ np.linalg.inv(S)
            self._event_logger.recover(
                "singular_innovation_covariance",
                "测量残差协方差 S 已恢复正常。",
            )
        except np.linalg.LinAlgError:
            self._event_logger.report(
                "singular_innovation_covariance",
                "测量残差协方差 S 接近奇异，使用伪逆计算卡尔曼增益。",
                interval_s=10.0,
            )
            try:
                K = self.P @ self.H.T @ np.linalg.pinv(S)
            except np.linalg.LinAlgError:
                self._event_logger.report(
                    "kalman_gain_failure",
                    "计算卡尔曼增益时发生线性代数错误，跳过更新。",
                    level=logging.ERROR,
                    interval_s=30.0,
                    exc_info=True,
                )
                return self.x
        self._event_logger.recover(
            "kalman_gain_failure",
            "卡尔曼增益计算已恢复正常。",
        )

        # y = z - H * x_k^- (y 是 1x1 标量)
        y = z - self.H @ self.x
        self.last_residual = float(y[0, 0])
        self.last_measurement_variance = float(current_R[0, 0])
        self.last_innovation_variance = float(S[0, 0])

        # x_k^+ = x_k^- + K * y
        # 当 R 很大 -> S 很大 -> K 很小 -> x 几乎不变 (等于预测值)
        # 当 R 很小 -> K 较大 -> x 被测量值修正
        self.x = self.x + K * y

        # P_k^+ = (I - K*H) * P_k^- * (I - K*H)^T + K * R * K^T
        I_KH = np.eye(self.P.shape[0]) - K @ self.H
        # 当 R 很大 -> K 很小 -> I_KH 接近 I -> P ≈ P_k^-
        # (这不完全对，P 应该 = P_k^-。Joseph Form 在这里是正确的。)
        self.P = (I_KH @ self.P @ I_KH.T) + (K @ current_R @ K.T)
        return self.x

    def get_state(self) -> np.ndarray:
        return self.x.flatten()

    def get_time_offset(self) -> float:
        return float(self.x[0, 0])

    def get_frequency_offset(self) -> float:
        return float(self.x[1, 0])

    def get_frequency_drift(self) -> float:
        return float(self.x[2, 0])

    def get_state_covariance(self) -> np.ndarray:
        return self.P
