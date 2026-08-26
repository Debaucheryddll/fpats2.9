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
from collections import deque
from time import time

import numpy as np
import pyqtgraph as pg
from linien_common.common import (
    DECIMATION,
    N_POINTS,
    SCOPE_CLOCK_HZ,
)
from linien_gui.config import DEFAULT_PLOT_RATE_LIMIT, N_COLORS, Color
from linien_gui.scope_frame import prepare_scope_display_frame
from linien_gui.scope_frame_export import (
    SCOPE_FRAME_EXPORT_COUNT,
    copy_scope_frame_for_export,
)
from linien_gui.utils import get_linien_app_instance
from linien_gui.voltage_calibration import (
    adc_restored_series_to_calibrated_vpp,
)
from PyQt5 import QtGui, QtWidgets
from PyQt5.QtCore import pyqtSignal
from pyqtgraph.Qt import QtCore

# NOTE: this is required for using a pen_width > 1. There is a bug though that causes
# the plot to be way too small. Therefore, we call PlotWidget.resize() after a while
pg.setConfigOptions(
    useOpenGL=True,
    # by default, pyqtgraph tries to clean some things up using atexit. This causes
    # problems with rpyc objects as their connection is already closed. Therefore, we
    # disable this cleanup.
    exitCleanup=False,
)

TARGET_RENDER_FPS = 200
DEFAULT_FRAME_DURATION_S = (N_POINTS - 1) * DECIMATION / SCOPE_CLOCK_HZ

logger = logging.getLogger(__name__)


class TimeXAxis(pg.AxisItem):
    """Plots x axis as time in seconds instead of point number."""

    def __init__(self, *args, parent=None, **kwargs):
        pg.AxisItem.__init__(self, *args, **kwargs)
        self.parent = parent
        self.app = get_linien_app_instance()
        self.app.connection_established.connect(self.on_connection_established)

    def on_connection_established(self):
        # we have to wait until parameters (of parent) is available
        QtCore.QTimer.singleShot(100, self.listen_to_parameter_changes)

    def listen_to_parameter_changes(self):
        self.on_lock_changed()

    def tickStrings(self, values, scale, spacing) -> list[str]:
        values = [scale * v for v in values]
        return [f"{v:.6g}" for v in values]

    def on_lock_changed(self, *args) -> None:
        self.picture = None
        self.update()


class PlotWidget(pg.PlotWidget):
    keyPressed = pyqtSignal(int)

    def __init__(self, *args, **kwargs):
        super(PlotWidget, self).__init__(
            *args,
            axisItems={"bottom": TimeXAxis(parent=self, orientation="bottom")},
            **kwargs,
        )
        self.app = get_linien_app_instance()
        self.app.connection_established.connect(self.on_connection_established)

        self.getAxis("bottom").enableAutoSIPrefix(True)
        self.setLabel("bottom", "Time", units="s")
        self.showGrid(x=True, y=True)

        # Causes auto-scale button (‘A’ in lower-left corner) to be hidden for this
        # PlotItem
        self.hideButtons()
        # we have our own "reset view" button instead
        self.reset_view_button = QtWidgets.QPushButton(self)
        self.reset_view_button.setText("Reset view")
        self.reset_view_button.setStyleSheet("padding: 10px; font-weight: bold")
        icon = QtGui.QIcon.fromTheme("view-restore")
        self.reset_view_button.setIcon(icon)
        self.reset_view_button.clicked.connect(self.reset_view)
        self.amplitude_unit_button = QtWidgets.QPushButton(self)
        self.amplitude_unit_button.setCheckable(True)
        self.amplitude_unit_button.setChecked(False)
        self.amplitude_unit_button.setText("Amplitude: Vpp")
        self.amplitude_unit_button.setToolTip(
            "Toggle calibrated Vpp and restored FPGA amplitude counts"
        )
        self.amplitude_unit_button.clicked.connect(self.toggle_amplitude_unit)
        self.position_reset_view_button()

        # copied from https://github.com/pyqtgraph/pyqtgraph/blob/master/pyqtgraph/graphicsItems/PlotItem/PlotItem.py#L133 # noqa: E501
        # whenever something changes, we check whether to show "auto scale" button
        self.plotItem.vb.sigStateChanged.connect(
            self.check_whether_to_show_reset_view_button
        )

        # user may zoom only as far out as there is still data
        # https://stackoverflow.com/questions/18868530/pyqtgraph-limit-zoom-to-upper-lower-bound-of-axes

        self.getViewBox().setLimits(
            xMin=0, xMax=DEFAULT_FRAME_DURATION_S, yMin=-1, yMax=1
        )

        self.amplitude_display_counts = False
        # Amplitude A/B use a dedicated calibrated-Vpp/counts axis so the normalized
        # error signal can retain its independent -1..1 scale on the left axis.
        self.amplitudeViewBox = pg.ViewBox()
        self.plotItem.showAxis("right")
        self.plotItem.scene().addItem(self.amplitudeViewBox)
        self.plotItem.getAxis("right").linkToView(self.amplitudeViewBox)
        self.plotItem.getAxis("right").setLabel("Amplitude", units="Vpp")
        self.amplitudeViewBox.setXLink(self.plotItem.vb)
        self.amplitudeViewBox.setLimits(xMin=0, xMax=DEFAULT_FRAME_DURATION_S, yMin=0)
        self.amplitudeViewBox.enableAutoRange(axis=pg.ViewBox.YAxis, enable=True)
        self.amplitudeViewBox.setMouseEnabled(y=False)
        self.plotItem.vb.sigResized.connect(self._update_amplitude_view_geometry)
        self._update_amplitude_view_geometry()

        # NOTE: increasing the pen width requires OpenGL, otherwise painting gets
        # horribly slow. See: https://github.com/pyqtgraph/pyqtgraph/issues/533
        # OpenGL is enabled in the beginning of this file.
        # NOTE: OpenGL has a bug that causes the plot to be way too small. Therefore,
        # self.resize() is called below.
        self.crosshair = pg.InfiniteLine(
            pos=DEFAULT_FRAME_DURATION_S / 2, pen=pg.mkPen("w", width=1)
        )
        self.addItem(self.crosshair)

        self.zeroLine = pg.PlotCurveItem(pen=pg.mkPen("w", width=1))
        self.addItem(self.zeroLine)
        self.errorSignal = pg.PlotCurveItem()
        self.addItem(self.errorSignal)
        self.amplitudeSignalA = pg.PlotCurveItem()
        self.amplitudeViewBox.addItem(self.amplitudeSignalA)
        self.amplitudeSignalB = pg.PlotCurveItem()
        self.amplitudeViewBox.addItem(self.amplitudeSignalB)

        self.zeroLine.setData([0, DEFAULT_FRAME_DURATION_S], [0, 0])
        self.errorSignal.setData([0, DEFAULT_FRAME_DURATION_S], [0, 0])

        self.connection = None
        self.parameters = None
        self.last_plot_data = None
        self._recent_display_frames = deque(maxlen=SCOPE_FRAME_EXPORT_COUNT)
        self._last_cached_frame_identity = None
        self.plot_max = 0
        self.plot_min = np.inf

        self._fixed_opengl_bug = False

        self.last_plot_time = 0
        self.plot_rate_limit = DEFAULT_PLOT_RATE_LIMIT

        # decouple data consumption from UI rendering:
        # callbacks only cache newest frame; rendering runs at fixed FPS
        self._latest_to_plot = None
        self._has_new_plot_frame = False
        self._render_timer = QtCore.QTimer(self)
        self._render_timer.setInterval(max(1, int(1000 / TARGET_RENDER_FPS)))
        self._render_timer.timeout.connect(self.render_latest_plot_frame)
        self._render_timer.start()

        self._should_reposition_reset_view_button = False

    def on_connection_established(self):
        self.parameters = self.app.parameters
        self.control = self.app.control

        for color_idx in range(N_COLORS):
            getattr(self.app.settings, f"plot_color_{color_idx}").add_callback(
                self.on_plot_settings_changed
            )
        self.app.settings.plot_line_width.add_callback(self.on_plot_settings_changed)
        self.app.settings.plot_line_opacity.add_callback(self.on_plot_settings_changed)

        self.app.add_decoded_to_plot_callback(self.on_new_plot_data_received)

        self._configure_simple_view()

    def _configure_simple_view(self) -> None:
        self.errorSignal.setVisible(False)
        self.amplitudeSignalA.setVisible(False)
        self.amplitudeSignalB.setVisible(False)

    def _to_data_coords(self, event):
        pos = self.plotItem.vb.mapSceneToView(event.pos())
        x, y = pos.x(), pos.y()
        return x, y

    def keyPressEvent(self, event):
        # we listen here in addition to the main window because some events are only
        # caught here
        self.keyPressed.emit(event.key())

    def on_plot_settings_changed(self, *args):
        pen_width = self.app.settings.plot_line_width.value

        for curve, color in {
            self.errorSignal: Color.ERROR_COMBINED,
            self.amplitudeSignalA: Color.ERROR1,
            self.amplitudeSignalB: Color.ERROR2,
        }.items():
            r, g, b, _ = getattr(self.app.settings, f"plot_color_{color.value}").value
            a = self.app.settings.plot_line_opacity.value
            style = QtCore.Qt.SolidLine
            curve.setPen(pg.mkPen((r, g, b, a), width=pen_width, style=style))

    def toggle_amplitude_unit(self, checked):
        self.amplitude_display_counts = bool(checked)
        unit = "counts" if self.amplitude_display_counts else "Vpp"
        self.amplitude_unit_button.setText(f"Amplitude: {unit}")
        self.plotItem.getAxis("right").setLabel("Amplitude", units=unit)
        self._has_new_plot_frame = self._latest_to_plot is not None

    def on_lock_changed(self, *args) -> None:
        self.setLabel("bottom", "Time", units="s")

    def on_new_plot_data_received(self, to_plot):
        # Keep only the newest frame. This prevents the GUI from spending time
        # rendering stale data and stabilizes UI load at fixed FPS.
        self._latest_to_plot = to_plot
        self._has_new_plot_frame = True

    def render_latest_plot_frame(self):
        if not self._has_new_plot_frame:
            return

        to_plot = self._latest_to_plot
        self._has_new_plot_frame = False

        time_beginning = time()
        if self._should_reposition_reset_view_button:
            self._should_reposition_reset_view_button = False
            self.position_reset_view_button()

        self.last_plot_time = time_beginning

        # NOTE: this is necessary if OpenGL is activated. Otherwise, the plot is way too
        # small. This command apparently causes a repaint and works fine even though the
        # values are nonsense.
        if not self._fixed_opengl_bug:
            self._fixed_opengl_bug = True
            self.resize(
                self.parent().frameGeometry().width(),
                self.parent().frameGeometry().height(),
            )

        if self.parameters.pause_acquisition.value:
            return

        if to_plot is None:
            return
        try:
            frame = prepare_scope_display_frame(to_plot)
        except (TypeError, ValueError):
            logger.exception("Ignoring invalid Scope display frame")
            return

        time_s = frame["time_s"]
        error_signal = frame["error_signal"]
        amplitude_signal_a = frame["amplitude_signal_a"]
        amplitude_signal_b = frame["amplitude_signal_b"]
        frame_end_s = float(time_s[-1])

        self.getViewBox().setLimits(xMin=0, xMax=frame_end_s)
        self.amplitudeViewBox.setLimits(xMin=0, xMax=frame_end_s, yMin=0)
        self.zeroLine.setData([0, frame_end_s], [0, 0])
        self.crosshair.setValue(frame_end_s / 2)

        self.errorSignal.setVisible(self.app.settings.show_error_signal.value)
        if self.app.settings.show_error_signal.value:
            self.errorSignal.setData(time_s, error_signal)

        amplitude_a_display = (
            amplitude_signal_a
            if self.amplitude_display_counts
            else adc_restored_series_to_calibrated_vpp(amplitude_signal_a, "A")
        )
        self.amplitudeSignalA.setVisible(self.app.settings.show_amplitude_a.value)
        if self.app.settings.show_amplitude_a.value:
            self.amplitudeSignalA.setData(time_s, amplitude_a_display)

        amplitude_b_display = (
            amplitude_signal_b
            if self.amplitude_display_counts
            else adc_restored_series_to_calibrated_vpp(amplitude_signal_b, "B")
        )
        self.amplitudeSignalB.setVisible(self.app.settings.show_amplitude_b.value)
        if self.app.settings.show_amplitude_b.value:
            self.amplitudeSignalB.setData(time_s, amplitude_b_display)

        self.last_plot_data = {
            "time_s": time_s,
            "error_signal": error_signal,
            "amplitude_signal_a": amplitude_a_display,
            "amplitude_signal_b": amplitude_b_display,
            "frame_metadata": frame["metadata"],
        }
        self._cache_displayed_scope_frame(
            time_s,
            error_signal,
            amplitude_signal_a,
            amplitude_signal_b,
            frame["metadata"],
        )

    def _cache_displayed_scope_frame(
        self,
        time_s,
        error_signal,
        amplitude_signal_a,
        amplitude_signal_b,
        metadata,
    ) -> None:
        identity = (metadata.get("sequence"), metadata.get("timestamp_utc"))
        if identity == self._last_cached_frame_identity:
            return
        self._last_cached_frame_identity = identity
        self._recent_display_frames.append(
            copy_scope_frame_for_export(
                {
                    "time_s": time_s,
                    "error_signal": error_signal,
                    "amplitude_signal_a": amplitude_signal_a,
                    "amplitude_signal_b": amplitude_signal_b,
                    "frame_metadata": metadata,
                }
            )
        )

    def get_recent_display_frames(self) -> list[dict]:
        """Return independent copies, ordered from oldest to newest."""

        return [
            copy_scope_frame_for_export(frame) for frame in self._recent_display_frames
        ]

    # called when widget is resized
    def _update_amplitude_view_geometry(self):
        self.amplitudeViewBox.setGeometry(self.plotItem.vb.sceneBoundingRect())
        self.amplitudeViewBox.linkedViewChanged(
            self.plotItem.vb, self.amplitudeViewBox.XAxis
        )

    def position_reset_view_button(self):
        pos = QtCore.QPoint(
            self.geometry().width() - self.reset_view_button.geometry().width() - 25,
            25,
        )
        self.reset_view_button.move(pos)
        self.amplitude_unit_button.adjustSize()
        self.amplitude_unit_button.move(
            pos.x() - self.amplitude_unit_button.width() - 10, pos.y()
        )

    def check_whether_to_show_reset_view_button(self):
        # copied from https://github.com/pyqtgraph/pyqtgraph/blob/master/pyqtgraph/graphicsItems/PlotItem/PlotItem.py#L1195 # noqa: E501
        auto_scale_disabled = not all(self.plotItem.vb.autoRangeEnabled())
        if auto_scale_disabled:
            self.reset_view_button.show()
        else:
            self.reset_view_button.hide()

    def reset_view(self):
        self.enableAutoRange()

    def resizeEvent(self, event, *args, **kwargs):
        super().resizeEvent(event, *args, **kwargs)

        # we don't do it directly here because this causes problems for some reason
        self._should_reposition_reset_view_button = True
