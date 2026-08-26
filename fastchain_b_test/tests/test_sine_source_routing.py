from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_internal_sine_source_replaces_adc_b_at_fastchain_boundary():
    source = (PROJECT_ROOT / "gateware" / "linien_module.py").read_text(
        encoding="utf-8"
    )

    assert "self.fast_a.adc.eq(self.analog.adc_a)" in source
    assert "self.fast_b.adc.eq(self.sine_source.output)" in source
    assert "self.fast_b.adc.eq(self.analog.adc_b)" not in source


def test_out1_and_out2_physical_routes_are_unchanged():
    source = (PROJECT_ROOT / "gateware" / "linien_module.py").read_text(
        encoding="utf-8"
    )

    assert "self.analog.dac_a.eq(self.sine_source_a.output)" in source
    assert "self.analog.dac_b.eq(self.logic.control_signal)" in source


def test_gui_identifies_the_second_source_as_internal():
    ui_source = (
        PROJECT_ROOT
        / "linien-gui"
        / "linien_gui"
        / "ui"
        / "modulation_sweep_panel.ui"
    ).read_text(encoding="utf-8")
    py_source = (
        PROJECT_ROOT
        / "linien-gui"
        / "linien_gui"
        / "ui"
        / "modulation_sweep_panel.py"
    ).read_text(encoding="utf-8")

    assert "Sine source (internal FastChain B input)" in ui_source
    assert 'self.label_7.setText("counts (internal ADC-equivalent)")' in py_source
    assert 'dac_raw_counts_to_estimated_vpp(\n            self.sineSourceAmplitudeSpinBox.value(), "B"' not in py_source
