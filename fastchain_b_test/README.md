# FastChain-B internal sine-source test backup

This directory is a snapshot of the files changed for the temporary
FastChain-B self-test route on 2026-08-18.

The backed-up gateware routes the second `sine_source` directly into the
signed 14-bit `fast_b.adc` input, bypassing physical ADC-B. Physical OUT1
remains driven by `sine_source_a`, and OUT2 remains driven by the PID control
signal. The GUI labels the second source as an internal FastChain-B input.

The directory preserves the original project-relative paths for all six
files:

- `gateware/linien_module.py`
- `linien-gui/linien_gui/ui/modulation_sweep_panel.py`
- `linien-gui/linien_gui/ui/modulation_sweep_panel.ui`
- `linien-server/linien_server/parameters.py`
- `tests/test_sine_source_register_mapping.py`
- `tests/test_sine_source_routing.py`

Before the snapshot was made, the targeted test run completed with
`13 passed`, and the DDS passed Migen elaboration.

To restore this experiment later, apply the FastChain-B-specific differences
from these snapshots instead of blindly overwriting the live files if the
main project has acquired newer changes.
