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

from linien_common.config import USER_DATA_PATH
from linien_gui.scope_frame_export import (
    SCOPE_FRAME_EXPORT_COUNT,
    SCOPE_FRAME_EXPORT_DIRECTORY_NAME,
    export_scope_frames,
    export_contiguous_scope_capture,
)
from linien_gui.utils import get_linien_app_instance
from PyQt5 import QtCore, QtWidgets


logger = logging.getLogger(__name__)
SCOPE_FRAME_EXPORT_DIRECTORY = USER_DATA_PATH / SCOPE_FRAME_EXPORT_DIRECTORY_NAME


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
        self.main_window.continuousCaptureButton.clicked.connect(
            self.capture_contiguous_scope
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
        self.reset_scope_frame_export_control()

    def shutdown_server(self) -> None:
        self.app.shutdown()

    def open_psd_window(self) -> None:
        self.app.open_psd_window()

    def open_device_manager(self) -> None:
        self.app.open_device_manager()

    def reset_scope_frame_export_control(self) -> None:
        checkbox = self.main_window.powerSamplingCheckBox
        checkbox.blockSignals(True)
        checkbox.setChecked(False)
        checkbox.blockSignals(False)
        checkbox.setToolTip(
            "Save the five most recently displayed complete Scope frames as "
            f"separate CSV files.\nOutput directory: {SCOPE_FRAME_EXPORT_DIRECTORY}"
        )

    def on_power_sampling_toggled(self, enabled: bool) -> None:
        if not enabled:
            return

        checkbox = self.main_window.powerSamplingCheckBox
        checkbox.setEnabled(False)
        try:
            frames = self.main_window.graphicsView.get_recent_display_frames()
            if len(frames) < SCOPE_FRAME_EXPORT_COUNT:
                QtWidgets.QMessageBox.warning(
                    self.main_window,
                    "Not enough Scope frames",
                    f"Only {len(frames)} complete frame(s) have been displayed. "
                    f"Wait until {SCOPE_FRAME_EXPORT_COUNT} frames are available "
                    "and try again.",
                )
                return

            output_paths = export_scope_frames(
                frames[-SCOPE_FRAME_EXPORT_COUNT:], SCOPE_FRAME_EXPORT_DIRECTORY
            )
            logger.info("Saved recent Scope frames: %s", output_paths)
            checkbox.setToolTip(
                f"Saved {SCOPE_FRAME_EXPORT_COUNT} Scope frames.\n"
                f"Latest output: {output_paths[-1]}"
            )
            QtWidgets.QMessageBox.information(
                self.main_window,
                "Scope frames saved",
                f"Saved {SCOPE_FRAME_EXPORT_COUNT} complete frames to:\n"
                f"{SCOPE_FRAME_EXPORT_DIRECTORY}\n\n"
                "File 1 is the oldest frame; file 5 is the newest.",
            )
        except (OSError, TypeError, ValueError):
            logger.exception("Failed to export recent Scope frames")
            QtWidgets.QMessageBox.critical(
                self.main_window,
                "Scope frame export failed",
                "The five Scope frames could not be saved. See linien.log for "
                "details.",
            )
        finally:
            checkbox.blockSignals(True)
            checkbox.setChecked(False)
            checkbox.blockSignals(False)
            checkbox.setEnabled(True)

    def capture_contiguous_scope(self) -> None:
        button = self.main_window.continuousCaptureButton
        button.setEnabled(False)
        button.setText("Capturing 81920 points...")
        QtWidgets.QApplication.processEvents()
        try:
            payload = self.control.exposed_capture_contiguous_scope()
            frame = pickle.loads(bytes(payload))
            output_path = export_contiguous_scope_capture(
                frame, SCOPE_FRAME_EXPORT_DIRECTORY
            )
            logger.info("Saved contiguous Scope capture: %s", output_path)
            QtWidgets.QMessageBox.information(
                self.main_window,
                "Continuous Scope capture saved",
                "Saved one gap-free 81920-point capture to:\n"
                f"{output_path}\n\n"
                "At decimation 8 this covers 5.24288 ms with 64 ns spacing.",
            )
        except Exception:
            logger.exception("Failed to capture/export contiguous Scope data")
            QtWidgets.QMessageBox.critical(
                self.main_window,
                "Continuous Scope capture failed",
                "The 81920-point capture did not pass its hardware integrity "
                "checks or could not be saved. See linien.log for details.",
            )
        finally:
            button.setText("Capture continuous 81920 points")
            button.setEnabled(True)

    def enable_or_disable_panels(self, *args) -> None:
        lock = self.parameters.lock.value

        def enable_panels(panel_names, condition: bool) -> None:
            for panel_name in panel_names:
                getattr(self.main_window, panel_name).setEnabled(condition)

        enable_panels(("generalPanel",), not lock)
