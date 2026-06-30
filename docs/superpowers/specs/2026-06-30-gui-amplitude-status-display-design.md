# GUI A/B Amplitude Status Display Design

## Goal

Display the Server-provided channel-A and channel-B amplitudes in the main
window Runtime status panel without changing any plot behavior.

## Scope

The Runtime status rows will be ordered as:

```text
Error
Power A (mW)
Amplitude A (a.u.)
Power B (mW)
Amplitude B (a.u.)
Kalman and remaining status rows
```

Two new value labels will be added:

- `amplitudeAValueLabel`
- `amplitudeBValueLabel`

`MainWindow.update_status_values()` will read:

- `amplitude_signal_a`
- `amplitude_signal_b`

Each value will be displayed with three decimal places. Missing, non-numeric,
non-finite, or negative values will display as `-`.

## Units

The Server restores the FPGA CORDIC output to the input I/Q amplitude scale,
but no physical voltage calibration is currently defined. The GUI therefore
labels these values as arbitrary units (`a.u.`) and performs no power scaling
or mW conversion.

## Non-Goals

- Do not change `plot_widget.py`.
- Do not replace or rename the existing Power A/B display.
- Do not change power calibration or mW conversion.
- Do not add amplitude history or new curves.
- Do not change FPGA or Server behavior.

## Verification

Automated tests will verify:

1. both new labels exist in `main_window.ui`;
2. each amplitude row is immediately below its matching power row;
3. the existing Power A/B labels remain unchanged;
4. `main_window.py` reads `amplitude_signal_a/b`;
5. the new value labels receive three-decimal amplitude text;
6. `plot_widget.py` remains unmodified by this task;
7. the UI compiles successfully with PyQt.
