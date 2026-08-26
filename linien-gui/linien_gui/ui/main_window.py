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

import logging
import pickle
from math import log

import linien_gui
import numpy as np
from linien_client.device import add_device, load_device, update_device
from linien_gui.amplitude_display import format_amplitude_sum, format_amplitude_value
from linien_gui.config import N_COLORS, UI_PATH, Color
from linien_gui.ui.right_panel import RightPanel
from linien_gui.ui.spin_box import CustomDoubleSpinBox
from linien_gui.ui.sweep_control import SweepControlWidget, SweepSlider
from linien_gui.utils import color_to_hex, get_linien_app_instance, set_window_icon
from linien_gui.voltage_calibration import ERROR_SIGNAL_COUNTS_PER_UNIT
from PyQt5 import QtWidgets, uic

ZOOM_STEP = 0.9
MAX_ZOOM = 50
MIN_ZOOM = 0

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)


def sweep_amplitude_to_zoom_step(amplitude):
    return round(log(amplitude, ZOOM_STEP))


class MainWindow(QtWidgets.QMainWindow):
    statusbar_unlocked: QtWidgets.QWidget
    legend_unlocked: QtWidgets.QHBoxLayout
    error1LegendLabel: QtWidgets.QLabel
    error2LegendLabel: QtWidgets.QLabel
    monitorLegendLabel: QtWidgets.QLabel
    combinedErrorLegendLabel: QtWidgets.QLabel
    sweepControlWidget: SweepControlWidget
    sweepAmplitudeSpinBox: CustomDoubleSpinBox
    sweepCenterSpinBox: CustomDoubleSpinBox
    sweepSlider: SweepSlider
    sweepStartStopPushButton: QtWidgets.QPushButton
    topLockPanelWidget: QtWidgets.QWidget
    errorValueLabel: QtWidgets.QLabel
    amplitudeAValueLabel: QtWidgets.QLabel
    amplitudeBValueLabel: QtWidgets.QLabel
    amplitudeSumValueLabel: QtWidgets.QLabel
    amplitudeSumThresholdValueLabel: QtWidgets.QLabel
    kalmanRunningValueLabel: QtWidgets.QLabel
    kalmanMeasurementModeValueLabel: QtWidgets.QLabel
    kalmanInputTimeOffsetValueLabel: QtWidgets.QLabel
    kalmanEstimatedTimeOffsetValueLabel: QtWidgets.QLabel
    kalmanTimeUncertaintyValueLabel: QtWidgets.QLabel
    scanTrackerStateValueLabel: QtWidgets.QLabel
    scanTrackerPowerLevelValueLabel: QtWidgets.QLabel
    pidSetpointValueLabel: QtWidgets.QLabel
    errorSignalLegendLabel: QtWidgets.QLabel
    rightPanel: RightPanel
    exportParametersButton: QtWidgets.QPushButton
    importParametersButton: QtWidgets.QPushButton
    newVersionAvailableLabel: QtWidgets.QLabel
    PIDParameterOptimizationButton: QtWidgets.QPushButton
    powerSamplingCheckBox: QtWidgets.QCheckBox
    continuousCaptureButton: QtWidgets.QPushButton
    settingsToolbox: QtWidgets.QToolBox
    generalPanel: QtWidgets.QWidget
    modSpectroscopyPanel: QtWidgets.QWidget
    loggingPanel: QtWidgets.QWidget
    viewPanel: QtWidgets.QWidget
    lockingPanel: QtWidgets.QWidget
    shutdownButton: QtWidgets.QPushButton
    closeButton: QtWidgets.QPushButton
    openDeviceManagerButton: QtWidgets.QPushButton

    def __init__(self, *args, **kwargs):
        super(MainWindow, self).__init__(*args, **kwargs)
        uic.loadUi(UI_PATH / "main_window.ui", self)
        set_window_icon(self)
        self.app = get_linien_app_instance()
        self.app.connection_established.connect(self.on_connection_established)

        # handle keyboard events
        self.setFocus()

        self.exportParametersButton.clicked.connect(self.export_parameters)
        self.importParametersButton.clicked.connect(self.import_parameters)

        self.graphicsView.keyPressed.connect(self.handle_key_press)

        # by default we hide it and just show when a new version is available
        self.newVersionAvailableLabel.hide()

    def on_connection_established(self):
        self.control = self.app.control
        self.parameters = self.app.parameters

        self.parameters.lock.add_callback(self.change_sweep_control_visibility)

        self.parameters.acquisition_scalar_state.add_callback(
            self.update_runtime_status
        )

        self.settingsToolbox.setCurrentIndex(0)

        for color_idx in range(N_COLORS):
            getattr(self.app.settings, f"plot_color_{color_idx}").add_callback(
                self.on_plot_color_changed
            )

        self.parameters.dual_channel.add_callback(self.update_legend_text)

    def change_sweep_control_visibility(self, *args):
        locked = self.parameters.lock.value

        self.sweepControlWidget.setVisible(not locked)
        self.topLockPanelWidget.setVisible(locked)
        self.statusbar_unlocked.setVisible(not locked)

    def on_plot_color_changed(self, *args):
        def set_color(el, color: Color):
            return el.setStyleSheet(
                "color: "
                + color_to_hex(
                    getattr(self.app.settings, f"plot_color_{color.value}").value
                )
            )

        set_color(self.error1LegendLabel, Color.ERROR1)
        set_color(self.error2LegendLabel, Color.ERROR2)
        set_color(self.monitorLegendLabel, Color.MONITOR)
        set_color(self.combinedErrorLegendLabel, Color.ERROR_COMBINED)
        set_color(self.errorSignalLegendLabel, Color.ERROR_COMBINED)

    def update_legend_text(self, dual_channel: bool) -> None:
        self.error1LegendLabel.setVisible(dual_channel)
        self.error2LegendLabel.setVisible(dual_channel)
        self.monitorLegendLabel.setVisible(not dual_channel)
        self.combinedErrorLegendLabel.setText(
            "error" if not dual_channel else "combined error"
        )

    def show(self, host: str, name: str) -> None:  # type: ignore[override]
        self.setWindowTitle(
            f"Linien spectroscopy lock {linien_gui.__version__}: {name} ({host})"
        )
        super().show()

    def closeEvent(self, *args, **kwargs):
        self.app.close_all_secondary_windows()
        super().closeEvent(*args, **kwargs)

    def show_new_version_available(self):
        self.newVersionAvailableLabel.show()

    def handle_key_press(self, key):
        logger.debug(f"key pressed {key}")

    def export_parameters(self):
        options = QtWidgets.QFileDialog.Options()
        # options |= QtWidgets.QFileDialog.DontUseNativeDialog
        default_ext = ".json"
        fn, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "QFileDialog.getSaveFileName()",
            "",
            f"JSON (*{default_ext})",
            options=options,
        )
        if fn:
            if not fn.endswith(default_ext):
                fn = fn + default_ext

            try:
                add_device(self.app.client.device, path=fn)
            except KeyError:
                logger.warning(
                    f"Device with key {self.app.client.device.key} already exists in"
                    f"{fn}. Updating the device instead."
                )
                update_device(self.app.client.device, path=fn)

    def import_parameters(self):
        options = QtWidgets.QFileDialog.Options()
        fn, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "QFileDialog.getSaveFileName()",
            "",
            "JSON (*.json)",
            options=options,
        )
        if fn:
            try:
                self.app.client.device = load_device(
                    self.app.client.device.key, path=fn
                )
                for name, value in self.app.client.device.parameters.items():
                    param = getattr(self.app.client.parameters, name)
                    param.value = value
                self.control.exposed_write_registers()
            except KeyError:
                logger.error("Unable to load device from file. Key doesn't exist.")

    def update_runtime_status(self, scalar_state) -> None:
        if isinstance(scalar_state, (bytes, bytearray, memoryview)):
            try:
                scalar_state = pickle.loads(scalar_state)
            except Exception:
                logger.exception("Ignoring invalid acquisition scalar state")
                return
        if not isinstance(scalar_state, dict) or not scalar_state:
            return

        def _format_value(value, decimals=2):
            if value is None:
                return "-"
            if isinstance(value, np.ndarray):
                return f"{np.mean(value):.{decimals}f}"
            if isinstance(value, float):
                if not np.isfinite(value):
                    return "-"
                return f"{value:.{decimals}f}"
            return str(value)

        def _format_running(value):
            if value is None:
                return "stopped"
            return "running" if bool(value) else "stopped"

        def _format_normalized_error(value):
            if value is None:
                return "-"
            if isinstance(value, np.ndarray):
                value = float(np.mean(value))
            try:
                normalized_error = float(value) / ERROR_SIGNAL_COUNTS_PER_UNIT
            except (TypeError, ValueError):
                return "-"
            if not np.isfinite(normalized_error):
                return "-"
            normalized_error = float(np.clip(normalized_error, -1.0, 1.0))
            return f"{normalized_error:.4f}"

        error_signal = scalar_state.get("error_signal")
        amplitude_signal_a = scalar_state.get("amplitude_signal_a")
        amplitude_signal_b = scalar_state.get("amplitude_signal_b")
        amplitude_signal_sum = scalar_state.get("amplitude_signal")
        amplitude_sum_threshold = scalar_state.get("amplitude_sum_threshold")
        kalman_running = scalar_state.get("kalman_running")
        kalman_measurement_mode = scalar_state.get("kalman_measurement_mode")
        kalman_input_time_offset_fs = scalar_state.get(
            "kalman_input_time_offset_fs"
        )
        kalman_estimated_time_offset_fs = scalar_state.get(
            "kalman_estimated_time_offset_fs"
        )
        kalman_time_uncertainty_fs = scalar_state.get(
            "kalman_time_uncertainty_fs"
        )
        scan_state = scalar_state.get("scan_tracker_state")
        scan_power_level = scalar_state.get("scan_tracker_power_level")
        pid_setpoint = scalar_state.get("pid_setpoint")

        state_map = {
            0: "BROAD_SEARCH",
            1: "NARROW_SEARCH",
            2: "LOCKED",
        }
        scan_state_text = (
            "-" if scan_state is None else state_map.get(scan_state, str(scan_state))
        )

        self.errorValueLabel.setText(_format_normalized_error(error_signal))
        self.amplitudeAValueLabel.setText(
            format_amplitude_value(amplitude_signal_a, "A")
        )
        self.amplitudeBValueLabel.setText(
            format_amplitude_value(amplitude_signal_b, "B")
        )
        self.amplitudeSumValueLabel.setText(
            format_amplitude_sum(
                amplitude_signal_a, amplitude_signal_b, amplitude_signal_sum
            )
        )
        self.amplitudeSumThresholdValueLabel.setText(
            _format_value(amplitude_sum_threshold)
        )
        self.kalmanRunningValueLabel.setText(_format_running(kalman_running))
        self.kalmanMeasurementModeValueLabel.setText(
            _format_value(kalman_measurement_mode)
        )
        self.kalmanInputTimeOffsetValueLabel.setText(
            _format_value(kalman_input_time_offset_fs)
        )
        self.kalmanEstimatedTimeOffsetValueLabel.setText(
            _format_value(kalman_estimated_time_offset_fs)
        )
        self.kalmanTimeUncertaintyValueLabel.setText(
            _format_value(kalman_time_uncertainty_fs, decimals=5)
        )
        self.scanTrackerStateValueLabel.setText(scan_state_text)
        self.scanTrackerPowerLevelValueLabel.setText(
            _format_value(scan_power_level)
        )
        self.pidSetpointValueLabel.setText(_format_value(pid_setpoint))
