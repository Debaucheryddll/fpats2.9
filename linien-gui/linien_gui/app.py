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
import signal
import sys
from time import monotonic

import click
from linien_client.connection import LinienClient
from linien_gui import __version__
from linien_gui.config import UI_PATH, load_settings
from linien_gui.ui.device_manager import DeviceManager
from linien_gui.ui.main_window import MainWindow
from linien_gui.ui.psd_window import PSDWindow
from linien_gui.ui.version_checker import VersionCheckerThread
from PyQt5 import QtWidgets
from PyQt5.QtCore import pyqtSignal
from pyqtgraph.Qt import QtCore

sys.path += [str(UI_PATH)]

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)


class LinienApp(QtWidgets.QApplication):
    connection_established = pyqtSignal()

    def __init__(self, *args, **kwargs):
        super(LinienApp, self).__init__(*args, **kwargs)

        self.settings = load_settings()
        self._decoded_to_plot_callbacks = []
        self._connection_perf_first_plot_logged = False

        self.main_window = MainWindow()
        self.device_manager = DeviceManager()
        self.psd_window = PSDWindow()
        self.device_manager.show()
        self.aboutToQuit.connect(self.quit)

    def client_connected(self, client: LinienClient):
        connect_ui_started = monotonic()
        logger.info(
            "CONN_PERF gui client_connected_start host=%s name=%s",
            client.device.host,
            client.device.name,
        )

        window_started = monotonic()
        self.device_manager.hide()
        self.main_window.show(client.device.host, client.device.name)
        logger.info(
            "CONN_PERF gui show_main_window elapsed_s=%.3f",
            monotonic() - window_started,
        )

        assign_started = monotonic()
        self.client = client
        self.control = client.control
        self.parameters = client.parameters
        logger.info(
            "CONN_PERF gui assign_connection_refs elapsed_s=%.3f",
            monotonic() - assign_started,
        )

        callback_started = monotonic()
        self.parameters.to_plot.add_callback(self._dispatch_to_plot_data)
        logger.info(
            "CONN_PERF gui register_to_plot_callback elapsed_s=%.3f",
            monotonic() - callback_started,
        )

        emit_started = monotonic()
        self.connection_established.emit()
        logger.info(
            "CONN_PERF gui connection_established_callbacks elapsed_s=%.3f",
            monotonic() - emit_started,
        )

        poll_started = monotonic()
        self.periodically_check_for_changed_parameters()
        logger.info(
            "CONN_PERF gui initial_change_poll elapsed_s=%.3f",
            monotonic() - poll_started,
        )

        version_started = monotonic()
        self.check_for_new_version()
        logger.info(
            "CONN_PERF gui version_checker_started elapsed_s=%.3f",
            monotonic() - version_started,
        )
        logger.info(
            "CONN_PERF gui client_connected_total elapsed_s=%.3f",
            monotonic() - connect_ui_started,
        )

    def periodically_check_for_changed_parameters(self):
        if hasattr(self, "client") and self.client and self.client.connected:
            try:
                self.parameters.check_for_changed_parameters()
            except AttributeError:
                logger.exception("check_for_changed_parameters() failed")

            QtCore.QTimer.singleShot(5, self.periodically_check_for_changed_parameters)

    def shutdown(self):
        self.client.control.exposed_shutdown()
        self.quit()

    def open_psd_window(self):
        # first hiding it, then showing it brings it to foregroud if it is in background
        self.psd_window.hide()
        self.psd_window.show()

    def open_device_manager(self):
        self.main_window.hide()
        self.device_manager.show()

        self.client.disconnect()
        del self.client

    def close_all_secondary_windows(self):
        self.psd_window.hide()

    def check_for_new_version(self):
        self.version_checker = VersionCheckerThread()
        self.version_checker.check_done.connect(self.new_version_available)
        self.version_checker.start()

    def new_version_available(self, new_version_available):
        if new_version_available:
            logger.info("New version available")
            self.main_window.show_new_version_available()
        else:
            logger.info("No new version available")
            QtCore.QTimer.singleShot(1000 * 60 * 60, self.check_for_new_version)

    def add_decoded_to_plot_callback(self, callback) -> None:
        self._decoded_to_plot_callbacks.append(callback)

    def _dispatch_to_plot_data(self, to_plot: bytes | dict | None) -> None:
        dispatch_started = monotonic()
        log_first_plot = (
            not self._connection_perf_first_plot_logged and to_plot is not None
        )

        if to_plot is None:
            return

        decoded = to_plot
        decode_started = monotonic()
        if isinstance(to_plot, (bytes, bytearray, memoryview)):
            try:
                decoded = pickle.loads(to_plot)
            except Exception:
                if log_first_plot:
                    self._connection_perf_first_plot_logged = True
                    logger.exception(
                        "CONN_PERF gui first_to_plot_dispatch_failed "
                        "payload_bytes=%s decode_s=%.6f",
                        len(to_plot),
                        monotonic() - decode_started,
                    )
                return
        elif not isinstance(to_plot, dict):
            return
        decode_elapsed = monotonic() - decode_started

        callbacks_started = monotonic()
        for callback in self._decoded_to_plot_callbacks:
            try:
                callback(decoded)
            except Exception:
                logger.exception(
                    "Decoded plot-data callback %r failed; continuing with the "
                    "remaining callbacks.",
                    callback,
                )
        callbacks_elapsed = monotonic() - callbacks_started

        if log_first_plot:
            self._connection_perf_first_plot_logged = True
            payload_bytes = len(to_plot) if hasattr(to_plot, "__len__") else None
            logger.info(
                "CONN_PERF gui first_to_plot_dispatch payload_bytes=%s "
                "decode_s=%.6f callbacks_s=%.6f total_s=%.6f "
                "callback_count=%d",
                payload_bytes,
                decode_elapsed,
                callbacks_elapsed,
                monotonic() - dispatch_started,
                len(self._decoded_to_plot_callbacks),
            )


# ignore type, otherwise "Argument 1 has incompatible type "Callable[[int, bool, str |
# None, bool], Any]"; expected <nothing>" is raised for click 8.1.4.
@click.command("linien")  # type: ignore[arg-type]
@click.version_option(__version__)
def main():
    app = LinienApp(sys.argv)
    logger.info("Starting Linien GUI")

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
