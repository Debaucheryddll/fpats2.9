# 文件: linien-server/linien_server/tracking/tpfc_tracker.py

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np


# 公共的工具函数用于定点数转换
from linien_server.tracking.fixed_point_utils import FixedPointConverter
from linien_server.tracking.kalman_runtime_recorder import (
    KalmanRuntimeCSVRecorder,
)
from linien_server.tracking.logging_utils import RepeatedEventLogger
from linien_server.tracking.timing_calibration import (
    TimingCalibration,
    TimingCalibrationResult,
)

# 导入您的卡尔曼滤波器类
from linien_server.kalman_filter import KalmanFilterTimeFrequency

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

DEBUG_SUMMARY_INTERVAL_S = 1.0
HEALTH_SUMMARY_INTERVAL_S = 5.0
WARNING_REPEAT_INTERVAL_S = 5.0
EXCEPTION_REPEAT_INTERVAL_S = 30.0
NORMALIZED_ERROR_PHYSICAL_LIMIT = 1.0
PID_EQUIV_ERROR_LIMIT = 0.95
DEFAULT_HARD_AMPLITUDE_THRESHOLD_RATIO = 0.5
FADE_HOLD_FREEZE_AFTER_S = 0.5
FADE_HOLD_VELOCITY_DECAY = 0.95
FADE_HOLD_DRIFT_DECAY = 0.80
FADE_HOLD_PROCESS_NOISE_STD_T = 0.05
FADE_HOLD_MAX_VELOCITY_FS_PER_S = 100.0


@dataclass(frozen=True)
class TimingCalibrationSnapshot:
    """One read-only observation of E converted to a timing offset."""

    monotonic_s: float
    calibration_id: str
    normalized_error: float
    received_amplitude: float
    time_offset_fs: float
    valid: bool
    reason: str


@dataclass(frozen=True)
class TimingCalibrationDiagnostics:
    """Thread-safe calibration observer state exposed to diagnostics."""

    latest: TimingCalibrationSnapshot | None
    total_samples: int
    valid_samples: int
    out_of_range_samples: int
    low_amplitude_samples: int
    non_finite_samples: int

    @property
    def valid_fraction(self) -> float:
        if self.total_samples == 0:
            return 0.0
        return self.valid_samples / self.total_samples


@dataclass(frozen=True)
class KalmanRuntimeDiagnostics:
    """Latest Kalman values converted to timing units for GUI diagnostics."""

    monotonic_s: float
    input_time_offset_fs: float
    estimated_time_offset_fs: float
    time_uncertainty_fs: float


class TPFCTrackerService(threading.Thread):
    """
    独立的 TPFC 跟踪服务，周期性执行卡尔曼滤波并更新 PID 目标。
    """

    def __init__(
        self,
        device,
        kalman_params,
        loop_interval_s=0.001,
        timing_calibration: TimingCalibration | None = None,
        runtime_recording_output_dir: str | Path | None = None,
    ):
        # loop_interval_s 决定了 Kalman Filter 的更新频率（例如 1000 Hz）
        super().__init__()
        self.device = device
        self.loop_interval = loop_interval_s
        self.params = dict(kalman_params)
        self.params.setdefault("dt", self.loop_interval)
        self._configured_hard_amplitude_threshold = self.params.pop(
            "hard_amplitude_threshold",
            None,
        )

        self._stop_event = threading.Event()
        # 关于寄存器读写操作在registers中进行定义，在卡尔曼线程中只需要调用即可
        self.registers = device

        # --- III. 卡尔曼滤波器实例化 ---
        self.kf = KalmanFilterTimeFrequency(**self.params)  # 使用参数传递来配置
        if self._configured_hard_amplitude_threshold is None:
            self.hard_amplitude_threshold = (
                self.kf.power_threshold
                * DEFAULT_HARD_AMPLITUDE_THRESHOLD_RATIO
            )
        else:
            self.hard_amplitude_threshold = min(
                max(0.0, float(self._configured_hard_amplitude_threshold)),
                self.kf.power_threshold,
            )

        # --- IV. 定点数转换参数 (需与 FPGA 位宽一致) ---
        self.FP_WIDTH = 25
        self.ERROR_FRAC_BITS = 10
        self.PID_ERROR_FRAC_BITS = 10
        self.TIME_TARGET_FRAC_BITS = 0
        self.FP_FRAC_BITS = self.ERROR_FRAC_BITS
        # FPGA定点误差信号到无量纲归一化误差E的兼容缩放。
        self.scale_factor_E = 1.0
        self.scale_factor_amplitude = 1.0
        self._initialized_from_fpga = False

        self.timing_calibration = (
            timing_calibration
            if timing_calibration is not None
            else TimingCalibration()
        )
        self._calibration_lock = threading.Lock()
        self._latest_calibration_snapshot = None
        self._calibration_total_samples = 0
        self._calibration_valid_samples = 0
        self._calibration_out_of_range_samples = 0
        self._calibration_low_amplitude_samples = 0
        self._calibration_non_finite_samples = 0
        self._diagnostics_lock = threading.Lock()
        self._latest_runtime_diagnostics = None
        self._runtime_recorder = (
            KalmanRuntimeCSVRecorder(runtime_recording_output_dir)
            if runtime_recording_output_dir is not None
            else None
        )

        now = time.monotonic()
        self._event_logger = RepeatedEventLogger(logger)
        self._last_debug_summary_monotonic = now
        self._last_health_summary_monotonic = now
        self._cycles_since_health_summary = 0
        self._overruns_since_health_summary = 0
        self._latest_log_values = None
        self._consecutive_hard_fade_cycles = 0
        self._fade_hold_freeze_cycles = max(
            1,
            int(round(FADE_HOLD_FREEZE_AFTER_S / max(self.loop_interval, 1e-9))),
        )

        logger.info(
            "TPFC时间标定观察器已启用: profile=%s, "
            "time_range=[-%s, +%s] fs, error_range=[%s, %s]",
            self.timing_calibration.profile.calibration_id,
            self.timing_calibration.profile.time_limit_fs,
            self.timing_calibration.profile.time_limit_fs,
            self.timing_calibration.min_error,
            self.timing_calibration.max_error,
        )

    def stop(self):
        self._stop_event.set()

    def get_latest_calibration_snapshot(
        self,
    ) -> TimingCalibrationSnapshot | None:
        """Return the latest immutable timing-calibration observation."""

        with self._calibration_lock:
            return self._latest_calibration_snapshot

    def get_calibration_diagnostics(
        self,
    ) -> TimingCalibrationDiagnostics:
        """Return an atomic snapshot of calibration counters and latest data."""

        with self._calibration_lock:
            return TimingCalibrationDiagnostics(
                latest=self._latest_calibration_snapshot,
                total_samples=self._calibration_total_samples,
                valid_samples=self._calibration_valid_samples,
                out_of_range_samples=(
                    self._calibration_out_of_range_samples
                ),
                low_amplitude_samples=(
                    self._calibration_low_amplitude_samples
                ),
                non_finite_samples=self._calibration_non_finite_samples,
            )

    def get_kalman_runtime_diagnostics(
        self,
    ) -> KalmanRuntimeDiagnostics | None:
        """Return the latest Kalman timing diagnostics for server/GUI display."""

        with self._diagnostics_lock:
            return self._latest_runtime_diagnostics

    def get_runtime_recording_status(self) -> dict:
        """Return thread-safe CSV recorder status for server-side diagnostics."""

        if self._runtime_recorder is None:
            return {
                "active": False,
                "path": None,
                "enqueued_rows": 0,
                "written_rows": 0,
                "dropped_rows": 0,
                "queued_rows": 0,
                "last_error": None,
            }
        return self._runtime_recorder.status()

    def _record_runtime_sample(
        self,
        *,
        normalized_error: float,
        received_amplitude: float,
        calibration_snapshot: TimingCalibrationSnapshot,
        estimated_time_offset_fs: float,
        time_uncertainty_fs: float,
        observation_valid: bool,
        observation_reason: str,
    ) -> bool:
        """Queue one synchronized Kalman iteration for asynchronous CSV output."""

        if self._runtime_recorder is None:
            return False
        return self._runtime_recorder.record(
            {
                "timestamp_utc": datetime.now(timezone.utc)
                .isoformat(timespec="microseconds")
                .replace("+00:00", "Z"),
                "error_e": float(normalized_error),
                "amplitude_ab_counts": float(received_amplitude),
                "kalman_input_dt_fs": float(calibration_snapshot.time_offset_fs),
                "kalman_estimated_dt_fs": float(estimated_time_offset_fs),
                "kalman_uncertainty_fs": float(time_uncertainty_fs),
                "measurement_mode": self.kf.measurement_mode or "uninitialized",
                "observation_valid": bool(observation_valid),
                "observation_reason": str(observation_reason),
            }
        )

    def _time_fs_to_pid_error(self, time_offset_fs: float) -> float:
        """Map the Kalman time estimate back to a bounded PID error signal.

        The Kalman state is kept in femtoseconds, matching the paper-like
        timing state. The FPGA PID input is still the normalized discriminator
        error E, so this helper performs the forward calibration before writing
        ``f_target_cmd``.
        """

        if not np.isfinite(time_offset_fs):
            return 0.0

        limit_fs = float(self.timing_calibration.profile.time_limit_fs)
        safe_time_fs = float(np.clip(time_offset_fs, -limit_fs, limit_fs))
        try:
            pid_error = float(self.timing_calibration.time_to_error(safe_time_fs))
        except (TypeError, ValueError, FloatingPointError):
            return 0.0

        if not np.isfinite(pid_error):
            return 0.0
        return float(np.clip(pid_error, -PID_EQUIV_ERROR_LIMIT, PID_EQUIV_ERROR_LIMIT))

    def _signed_fixed_raw(self, value: float, fractional_bits: int) -> int:
        """Return a saturated two's-complement raw value for a signed CSR."""

        if not np.isfinite(value):
            value = 0.0
        scale = 1 << fractional_bits
        scaled = int(round(float(value) * scale))
        min_scaled = -(1 << (self.FP_WIDTH - 1))
        max_scaled = (1 << (self.FP_WIDTH - 1)) - 1
        scaled = min(max(scaled, min_scaled), max_scaled)
        return scaled % (1 << self.FP_WIDTH)

    def _unsigned_integer_raw(self, value: float) -> int:
        """Return a saturated non-negative integer value for an unsigned CSR."""

        if not np.isfinite(value):
            value = 0.0
        max_value = (1 << self.FP_WIDTH) - 1
        return min(max(int(round(float(value))), 0), max_value)

    def _current_time_uncertainty(self) -> float:
        """Return the Kalman one-sigma timing uncertainty in femtoseconds."""
        time_variance = max(float(self.kf.P[0, 0]), 0.0)
        return float(np.sqrt(time_variance))

    def _update_runtime_diagnostics(
        self,
        calibration_snapshot: TimingCalibrationSnapshot,
        estimated_time_offset_fs: float,
        time_uncertainty_fs: float,
    ) -> KalmanRuntimeDiagnostics:
        """Store a GUI-facing snapshot of the latest Kalman timing state."""

        snapshot = KalmanRuntimeDiagnostics(
            monotonic_s=time.monotonic(),
            input_time_offset_fs=calibration_snapshot.time_offset_fs,
            estimated_time_offset_fs=float(estimated_time_offset_fs),
            time_uncertainty_fs=float(time_uncertainty_fs),
        )
        with self._diagnostics_lock:
            self._latest_runtime_diagnostics = snapshot
        return snapshot

    def _observe_timing_calibration(
        self,
        normalized_error: float,
        received_amplitude: float,
    ) -> TimingCalibrationSnapshot:
        """Convert E to fs for diagnostics without changing the Kalman input."""

        amplitude_threshold = self.hard_amplitude_threshold
        if not np.isfinite(received_amplitude):
            result = TimingCalibrationResult(
                time_offset_fs=float("nan"),
                valid=False,
                reason="non_finite_amplitude",
            )
        elif (
            np.isfinite(normalized_error)
            and received_amplitude < amplitude_threshold
        ):
            result = TimingCalibrationResult(
                time_offset_fs=float("nan"),
                valid=False,
                reason="low_amplitude",
            )
        else:
            result = self.timing_calibration.calibrate(normalized_error)

        snapshot = TimingCalibrationSnapshot(
            monotonic_s=time.monotonic(),
            calibration_id=(
                self.timing_calibration.profile.calibration_id
            ),
            normalized_error=float(normalized_error),
            received_amplitude=float(received_amplitude),
            time_offset_fs=result.time_offset_fs,
            valid=result.valid,
            reason=result.reason,
        )
        with self._calibration_lock:
            self._latest_calibration_snapshot = snapshot
            self._calibration_total_samples += 1
            if result.valid:
                self._calibration_valid_samples += 1
            elif result.reason == "out_of_range":
                self._calibration_out_of_range_samples += 1
            elif result.reason == "low_amplitude":
                self._calibration_low_amplitude_samples += 1
            else:
                self._calibration_non_finite_samples += 1

        if result.reason == "low_amplitude":
            self._event_logger.report(
                "timing_calibration_low_amplitude",
                "时间标定幅值和低于门限，误差信号无效"
                f"(E={normalized_error}, amplitude_counts={received_amplitude}, "
                f"threshold={amplitude_threshold})，calibrated_fs 保持 NaN。",
                interval_s=WARNING_REPEAT_INTERVAL_S,
            )
        elif (
            np.isfinite(received_amplitude)
            and received_amplitude >= amplitude_threshold
        ):
            self._event_logger.recover(
                "timing_calibration_low_amplitude",
                "时间标定幅值和已恢复至门限以上，重新启用误差信号标定。",
            )

        if result.reason == "out_of_range":
            self._event_logger.report(
                "timing_calibration_out_of_range",
                "时间标定观察值越界，保持现有归一化误差Kalman路径"
                f"(E={normalized_error}, "
                f"valid=[{self.timing_calibration.min_error}, "
                f"{self.timing_calibration.max_error}])。",
                interval_s=WARNING_REPEAT_INTERVAL_S,
            )
        elif result.valid:
            self._event_logger.recover(
                "timing_calibration_out_of_range",
                "时间标定观察值已恢复到有效范围。",
            )
        return snapshot

    def read_scan_tracking_status(self) -> dict[str, int]:
        """Return PL scan-tracking status (FSM + time-command output).

        The values originate from the ``ScanTrackingController`` CSRs exposed as
        ``scan_tracker_fsm_state`` and ``scan_tracker_time_command_out`` in the
        CSR map. This allows PS-side services or diagnostics to observe PL scan
        behavior without touching the gateware directly.
        """

        return self.registers.read_scan_tracker_status()

    def run(self):
        logger.info(
            "TPFC跟踪服务启动: requested_rate=%s Hz, interval=%s s",
            1 / self.loop_interval,
            self.loop_interval,
        )
        if self._runtime_recorder is not None:
            self._runtime_recorder.start()
        try:
            while not self._stop_event.is_set():
                start_time = time.time()
                self._cycles_since_health_summary += 1
                try:
                    self.process_tracking_step()
                    self._event_logger.recover(
                        "tracker_loop_failure",
                        "TPFC跟踪循环已恢复正常。",
                    )
                except Exception:
                    self._event_logger.report(
                        "tracker_loop_failure",
                        "TPFC跟踪循环发生未处理异常。",
                        level=logging.ERROR,
                        interval_s=EXCEPTION_REPEAT_INTERVAL_S,
                        exc_info=True,
                    )

                # 控制循环速率
                elapsed_time = time.time() - start_time
                sleep_time = self.loop_interval - elapsed_time
                if sleep_time > 0:
                    time.sleep(sleep_time)
                else:
                    self._overruns_since_health_summary += 1
                self._maybe_log_summaries()
        finally:
            if self._runtime_recorder is not None:
                self._runtime_recorder.stop()
            logger.info("TPFC跟踪服务已停止。")

    def _maybe_log_summaries(self):
        """Emit one compact debug/health line at time-based intervals."""

        if self._latest_log_values is None:
            return

        now = time.monotonic()
        (
            normalized_error,
            received_amplitude,
            estimated_x,
            estimated_f,
            time_uncertainty,
            calibrated_time_fs,
            calibration_reason,
            pid_equiv_error,
        ) = self._latest_log_values

        if (
            logger.isEnabledFor(logging.DEBUG)
            and now - self._last_debug_summary_monotonic
            >= DEBUG_SUMMARY_INTERVAL_S
        ):
            logger.debug(
                "TPFC周期摘要: E=%s calibrated_fs=%s cal_status=%s "
                "amplitude_counts=%s time_fs=%s rate_fs_s=%s uncertainty_fs=%s "
                "pid_equiv_E=%s mode=%s "
                "residual=%s R=%s",
                normalized_error,
                calibrated_time_fs,
                calibration_reason,
                received_amplitude,
                estimated_x,
                estimated_f,
                time_uncertainty,
                pid_equiv_error,
                self.kf.measurement_mode,
                self.kf.last_residual,
                self.kf.last_measurement_variance,
            )
            self._last_debug_summary_monotonic = now

        health_elapsed = now - self._last_health_summary_monotonic
        if health_elapsed < HEALTH_SUMMARY_INTERVAL_S:
            return

        measured_rate = (
            self._cycles_since_health_summary / health_elapsed
            if health_elapsed > 0
            else 0.0
        )
        calibration_diagnostics = self.get_calibration_diagnostics()
        logger.info(
            "TPFC健康摘要: loop_hz=%.2f E=%s calibrated_fs=%s "
            "cal_status=%s cal_valid=%.3f amplitude_counts=%s time_fs=%s "
            "uncertainty_fs=%s pid_equiv_E=%s mode=%s overruns=%d",
            measured_rate,
            normalized_error,
            calibrated_time_fs,
            calibration_reason,
            calibration_diagnostics.valid_fraction,
            received_amplitude,
            estimated_x,
            time_uncertainty,
            pid_equiv_error,
            self.kf.measurement_mode,
            self._overruns_since_health_summary,
        )
        self._last_health_summary_monotonic = now
        self._cycles_since_health_summary = 0
        self._overruns_since_health_summary = 0

    def _is_kalman_observation_usable(
        self,
        normalized_error: float,
        received_amplitude: float,
        calibration_snapshot: TimingCalibrationSnapshot | None = None,
    ) -> tuple[bool, str]:
        """Classify whether the current E sample may enter Kalman update."""

        if not np.isfinite(normalized_error) or not np.isfinite(
            received_amplitude
        ):
            return False, "non_finite_measurement"

        if abs(normalized_error) > NORMALIZED_ERROR_PHYSICAL_LIMIT:
            return False, "physical_range_violation"

        if received_amplitude < self.hard_amplitude_threshold:
            return False, "hard_low_amplitude"

        if calibration_snapshot is not None:
            if not calibration_snapshot.valid:
                return False, calibration_snapshot.reason
        else:
            calibration_result = self.timing_calibration.calibrate(
                normalized_error
            )
            if not calibration_result.valid:
                return False, calibration_result.reason

        return True, "usable"

    def _read_measurements(self):
        """从 CSR 读取误差和信号幅值，并转换为浮点量。"""

        raw_e = self.registers.read_error_signal()
        raw_amplitude = self.registers.read_amplitude_signal()

        z_measurement = (
            FixedPointConverter.fixed_to_float(
                raw_e, self.FP_WIDTH, self.ERROR_FRAC_BITS
            )
            * self.scale_factor_E
        )
        received_amplitude = (
            FixedPointConverter.cordic_magnitude_to_amplitude(
                raw_amplitude, self.FP_WIDTH, self.ERROR_FRAC_BITS
            )
            * self.scale_factor_amplitude
        )

        return z_measurement, received_amplitude

    def process_tracking_step(self):
        """执行一次完整的读-滤波-写循环"""
        # 1. 读取 FPGA 输入
        # raw_e = self.csr_error_signal.read()
        try:
            z_measurement, received_amplitude = self._read_measurements()
        except Exception:  # 读取或转换异常时跳过本周期
            self._event_logger.report(
                "measurement_read_failure",
                "读取误差/幅值寄存器失败，跳过本周期。",
                level=logging.ERROR,
                interval_s=EXCEPTION_REPEAT_INTERVAL_S,
                exc_info=True,
            )
            return
        self._event_logger.recover(
            "measurement_read_failure",
            "误差/幅值寄存器读取已恢复正常。",
        )
        calibration_snapshot = self._observe_timing_calibration(
            z_measurement,
            received_amplitude,
        )

        # 保护：如果测量或幅值为 NaN/Inf，则不更新滤波器，避免破坏状态矩阵
        if not np.isfinite(z_measurement) or not np.isfinite(received_amplitude):
            self._record_runtime_sample(
                normalized_error=z_measurement,
                received_amplitude=received_amplitude,
                calibration_snapshot=calibration_snapshot,
                estimated_time_offset_fs=float(self.kf.x[0, 0]),
                time_uncertainty_fs=self._current_time_uncertainty(),
                observation_valid=False,
                observation_reason="non_finite_measurement",
            )
            self._event_logger.report(
                "non_finite_measurement",
                "检测到非有限测量值"
                f"(z={z_measurement}, amplitude_counts={received_amplitude})，"
                "跳过本周期。",
                interval_s=WARNING_REPEAT_INTERVAL_S,
            )
            return
        self._event_logger.recover(
            "non_finite_measurement",
            "误差/幅值测量已恢复为有限值。",
        )
        observation_usable, observation_reason = self._is_kalman_observation_usable(
            z_measurement,
            received_amplitude,
            calibration_snapshot,
        )
        self.kf.set_measurement_mode_for_power(received_amplitude)
        if not observation_usable:
            self._event_logger.report(
                "kalman_observation_rejected",
                "Kalman观测值被拒绝，当前周期只使用predict "
                f"(reason={observation_reason}, E={z_measurement}, "
                f"amplitude_counts={received_amplitude}, "
                f"hard_threshold_counts={self.hard_amplitude_threshold}, "
                f"normal_threshold_counts={self.kf.power_threshold})。",
                interval_s=WARNING_REPEAT_INTERVAL_S,
            )
        else:
            self._event_logger.recover(
                "kalman_observation_rejected",
                "Kalman观测值已恢复有效，重新启用update。",
            )
        if not self._initialized_from_fpga:
            if not observation_usable:
                self._record_runtime_sample(
                    normalized_error=z_measurement,
                    received_amplitude=received_amplitude,
                    calibration_snapshot=calibration_snapshot,
                    estimated_time_offset_fs=float(self.kf.x[0, 0]),
                    time_uncertainty_fs=self._current_time_uncertainty(),
                    observation_valid=False,
                    observation_reason=observation_reason,
                )
                self._event_logger.report(
                    "kalman_initialization_waiting",
                    "Kalman初始化等待有效观测值，拒绝用异常E初始化 "
                    f"(reason={observation_reason}, E={z_measurement}, "
                    f"amplitude_counts={received_amplitude})。",
                    interval_s=WARNING_REPEAT_INTERVAL_S,
                )
                return
            self._event_logger.recover(
                "kalman_initialization_waiting",
                "Kalman初始化观测值已恢复有效。",
            )
            measured_time_offset_fs = calibration_snapshot.time_offset_fs
            # Initialize the timing-domain Kalman state from calibrated fs.
            self.kf.x[0, 0] = measured_time_offset_fs
            self._initialized_from_fpga = True
            self._update_runtime_diagnostics(
                calibration_snapshot,
                self.kf.x[0, 0],
                self._current_time_uncertainty(),
            )
            self._record_runtime_sample(
                normalized_error=z_measurement,
                received_amplitude=received_amplitude,
                calibration_snapshot=calibration_snapshot,
                estimated_time_offset_fs=float(self.kf.x[0, 0]),
                time_uncertainty_fs=self._current_time_uncertainty(),
                observation_valid=True,
                observation_reason=observation_reason,
            )
            logger.info(
                "TPFC Kalman 初始状态已根据标定时间初始化: E=%s, time_fs=%s",
                z_measurement,
                measured_time_offset_fs,
            )
            return

        # 3. 卡尔曼滤波运算
        if observation_usable:
            self._consecutive_hard_fade_cycles = 0
            measured_time_offset_fs = calibration_snapshot.time_offset_fs
            self.kf.predict()
            self.kf.update(measured_time_offset_fs, received_amplitude)
        else:
            if observation_reason == "hard_low_amplitude":
                self._consecutive_hard_fade_cycles += 1
                freeze_velocity = (
                    self._consecutive_hard_fade_cycles
                    > self._fade_hold_freeze_cycles
                )
                self.kf.predict_fade_hold(
                    velocity_decay=(
                        0.0 if freeze_velocity else FADE_HOLD_VELOCITY_DECAY
                    ),
                    drift_decay=0.0 if freeze_velocity else FADE_HOLD_DRIFT_DECAY,
                    hold_process_noise_std_t=FADE_HOLD_PROCESS_NOISE_STD_T,
                    max_velocity=(
                        0.0
                        if freeze_velocity
                        else FADE_HOLD_MAX_VELOCITY_FS_PER_S
                    ),
                )
                if freeze_velocity:
                    self.kf.x[1, 0] = 0.0
                    self.kf.x[2, 0] = 0.0
            else:
                self._consecutive_hard_fade_cycles = 0
                self.kf.predict()
            self.kf.last_residual = None
            self.kf.last_measurement_variance = None
            self.kf.last_innovation_variance = None

        # 4. 提取当前最优时间域估计，并生成 PID 可用的等效误差信号。
        estimated_time_offset_fs = float(self.kf.x[0, 0])
        estimated_rate_fs_per_s = float(self.kf.x[1, 0])
        time_uncertainty_fs = self._current_time_uncertainty()
        pid_equiv_error = self._time_fs_to_pid_error(estimated_time_offset_fs)
        amplitude_threshold = self.kf.power_threshold

        # 5. 写入 FPGA 目标值：
        #    x_target_cmd: integer fs for scan tracking
        #    f_target_cmd: Q10 normalized equivalent E for PID
        #    t_target_cmd: integer fs one-sigma uncertainty for scan tracking
        raw_x_target = self._signed_fixed_raw(
            estimated_time_offset_fs,
            self.TIME_TARGET_FRAC_BITS,
        )
        raw_pid_error_target = FixedPointConverter.float_to_fixed(
            pid_equiv_error, self.FP_WIDTH, self.PID_ERROR_FRAC_BITS
        )
        raw_time_uncertain_target = self._unsigned_integer_raw(time_uncertainty_fs)
        raw_amplitude_threshold_target = (
            FixedPointConverter.amplitude_to_cordic_magnitude(
                amplitude_threshold, self.FP_WIDTH, self.ERROR_FRAC_BITS
            )
        )
        # 6. 写入 CSR Storage，更新 PID 的目标设定值
        self.registers.write_kalman_targets(
            raw_x_target,
            raw_pid_error_target,
            raw_time_uncertain_target,
            raw_amplitude_threshold_target,
        )
        self._latest_log_values = (
            z_measurement,
            received_amplitude,
            estimated_time_offset_fs,
            estimated_rate_fs_per_s,
            time_uncertainty_fs,
            calibration_snapshot.time_offset_fs,
            calibration_snapshot.reason,
            pid_equiv_error,
        )
        self._update_runtime_diagnostics(
            calibration_snapshot,
            estimated_time_offset_fs,
            time_uncertainty_fs,
        )
        self._record_runtime_sample(
            normalized_error=z_measurement,
            received_amplitude=received_amplitude,
            calibration_snapshot=calibration_snapshot,
            estimated_time_offset_fs=estimated_time_offset_fs,
            time_uncertainty_fs=time_uncertainty_fs,
            observation_valid=observation_usable,
            observation_reason=observation_reason,
        )
