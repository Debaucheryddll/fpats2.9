from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLOT_WIDGET = (
    PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "plot_widget.py"
)


def test_plot_uses_amplitude_a_b_instead_of_power_a_b_for_channel_curves():
    source = PLOT_WIDGET.read_text(encoding="utf-8")

    assert 'frame["amplitude_signal_a"]' in source
    assert 'frame["amplitude_signal_b"]' in source
    assert 'frame["error_signal"]' in source
    assert "prepare_scope_display_frame(to_plot)" in source
    assert "amplitude_a_history" not in source
    assert "amplitude_b_history" not in source
    assert "power_signal_a, self.power_a_history" not in source
    assert "power_signal_b, self.power_b_history" not in source


def test_amplitude_curves_default_to_calibrated_vpp_and_toggle_counts():
    source = PLOT_WIDGET.read_text(encoding="utf-8")

    assert "adc_restored_series_to_calibrated_vpp" in source
    assert 'setLabel("Amplitude", units="Vpp")' in source
    assert 'self.amplitude_unit_button.setText("Amplitude: Vpp")' in source
    assert "self.amplitude_display_counts = bool(checked)" in source
    assert "self.amplitudeViewBox.setLimits(xMin=0, xMax=frame_end_s, yMin=0)" in source
    assert "enableAutoRange(axis=pg.ViewBox.YAxis, enable=True)" in source
