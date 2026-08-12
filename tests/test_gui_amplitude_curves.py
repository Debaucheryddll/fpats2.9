from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLOT_WIDGET = (
    PROJECT_ROOT / "linien-gui" / "linien_gui" / "ui" / "plot_widget.py"
)


def test_plot_uses_amplitude_a_b_instead_of_power_a_b_for_channel_curves():
    source = PLOT_WIDGET.read_text(encoding="utf-8")

    assert 'to_plot.get("amplitude_signal_a")' in source
    assert 'to_plot.get("amplitude_signal_b")' in source
    assert "amplitude_signal_a, self.amplitude_a_history" in source
    assert "amplitude_signal_b, self.amplitude_b_history" in source
    assert "power_signal_a, self.power_a_history" not in source
    assert "power_signal_b, self.power_b_history" not in source


def test_amplitude_curves_use_calibrated_vpp_and_fixed_zero_to_two_axis():
    source = PLOT_WIDGET.read_text(encoding="utf-8")

    assert "amplitude_a_series / AMPLITUDE_COUNTS_PER_VOLT" in source
    assert "amplitude_b_series / AMPLITUDE_COUNTS_PER_VOLT" in source
    assert 'setLabel("Amplitude", units="Vpp")' in source
    assert "self.amplitudeViewBox.setLimits(xMin=0, xMax=2048, yMin=0, yMax=2)" in source
    assert "self.amplitudeViewBox.setYRange(0, 2, padding=0)" in source
