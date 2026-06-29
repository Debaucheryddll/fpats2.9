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

from linien_gui.utils import get_linien_app_instance
from PyQt5 import QtCore, QtWidgets


class RightPanel(QtWidgets.QWidget):
    def __init__(self, *args, **kwargs) -> None:
        super(RightPanel, self).__init__(*args, **kwargs)
        self.app = get_linien_app_instance()
        self.app.connection_established.connect(self.on_connection_established)
        QtCore.QTimer.singleShot(100, self.ready)

    def ready(self) -> None:
        self.main_window = self.app.main_window
        self.main_window.closeButton.clicked.connect(self.app.quit)
        self.main_window.shutdownButton.clicked.connect(self.shutdown_server)
        self.main_window.openDeviceManagerButton.clicked.connect(
            self.open_device_manager
        )
        self.main_window.PIDParameterOptimizationButton.clicked.connect(
            self.open_psd_window
        )
        self.main_window.powerSamplingCheckBox.toggled.connect(
            self.on_power_sampling_toggled
        )

    def on_connection_established(self) -> None:
        self.parameters = self.app.parameters
        self.control = self.app.control

        self.parameters.lock.add_callback(self.enable_or_disable_panels)

        def highlight_psd_button(locked: bool) -> None:
            self.main_window.PIDParameterOptimizationButton.setStyleSheet(
                "background: #00aa00;" if locked else ""
            )

        self.parameters.lock.add_callback(highlight_psd_button)
        self.refresh_power_sampling_status()

    def shutdown_server(self) -> None:
        self.app.shutdown()

    def open_psd_window(self) -> None:
        self.app.open_psd_window()

    def open_device_manager(self) -> None:
        self.app.open_device_manager()

    def refresh_power_sampling_status(self) -> None:
        status = self.control.exposed_get_power_ab_recording_status()
        self.update_power_sampling_control(status)

    def update_power_sampling_control(self, status) -> None:
        running = bool(status.get("running"))
        path = status.get("path")
        rate_hz = status.get("rate_hz")
        checkbox = self.main_window.powerSamplingCheckBox
        checkbox.blockSignals(True)
        checkbox.setChecked(running)
        checkbox.blockSignals(False)
        rate_text = f"{rate_hz:g} Hz" if isinstance(rate_hz, (int, float)) else "20 Hz"
        tooltip = f"Power A/B CSV sampling rate: {rate_text}."
        if path:
            tooltip += f"\nCurrent output: {path}"
        checkbox.setToolTip(tooltip)

    def on_power_sampling_toggled(self, enabled: bool) -> None:
        if not hasattr(self, "control"):
            return
        if enabled:
            status = self.control.exposed_start_power_ab_recording()
        else:
            status = self.control.exposed_stop_power_ab_recording()
        self.update_power_sampling_control(status)


    def enable_or_disable_panels(self, *args) -> None:
        lock = self.parameters.lock.value


        def enable_panels(panel_names, condition: bool) -> None:
            for panel_name in panel_names:
                getattr(self.main_window, panel_name).setEnabled(condition)
        enable_panels(("generalPanel",), not lock)
