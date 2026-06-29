# FPGA A/B Amplitude Relative Gain Design

## Goal

Add two independently adjustable amplitude gains so the two BPD channels can be
balanced before the FPGA calculates the normalized error signal. Both gains
default to `1.0` and are adjustable from the GUI.

## Selected Architecture

Apply gain after each CORDIC magnitude calculation:

```text
I/Q A -> CORDIC -> gain A -> saturation -> corrected amplitude A --+
                                                                    +-> error
I/Q B -> CORDIC -> gain B -> saturation -> corrected amplitude B --+

corrected amplitudes -> existing smoothing -> amplitude CSRs -> Server/GUI
```

The corrected amplitudes are:

```text
A_corrected = saturate(A_cordic * gain_a)
B_corrected = saturate(B_cordic * gain_b)
E = (A_corrected - B_corrected) / (A_corrected + B_corrected)
```

Applying gain after CORDIC requires two multipliers. Applying it to I and Q
before CORDIC would require four multipliers and would reduce CORDIC headroom.
A Server-only correction is rejected because it would not correct the FPGA
error signal.

## Gateware Interface

`ErrorSignalCalculator` exposes two writable CSRs:

- `amplitude_gain_a`
- `amplitude_gain_b`

Each CSR is an unsigned 16-bit Q4.12 value:

- reset value: `4096`, representing `1.0`
- representable range: `0` through approximately `15.9998`
- supported GUI range: `0.0` through `8.0`
- GUI step: `0.001`

Each 25-bit CORDIC magnitude is multiplied by its 16-bit gain. The multiplier
result is registered for one pipeline stage, shifted right by 12 fractional
bits, and saturated to the unsigned 25-bit amplitude range. Saturation prevents
large gains from wrapping into a small amplitude.

The corrected, saturated amplitudes replace the raw CORDIC magnitudes as the
inputs to:

- the normalized error numerator and denominator;
- the existing amplitude smoothing filters;
- the A, B, and summed amplitude outputs.

Consequently, the Server's existing CORDIC gain correction remains valid and
does not need an additional software gain. The gain is already present in the
FPGA-reported amplitude.

## Server Parameters and CSR Conversion

The Server adds two persistent parameters:

- `amplitude_gain_a`, default `1.0`, range `0.0` to `8.0`
- `amplitude_gain_b`, default `1.0`, range `0.0` to `8.0`

`Registers.write_registers()` converts each parameter using:

```text
raw_gain = round(gain * 4096)
```

and writes the results to:

- `err_calc_amplitude_gain_a`
- `err_calc_amplitude_gain_b`

The CSR map is regenerated from Gateware when the FPGA image is built. The
generated CSR map and the deployed Server package must come from the same
source revision.

## GUI

The General panel's dual-channel section gains two `QDoubleSpinBox` controls:

- `Amplitude gain A`
- `Amplitude gain B`

Both controls:

- display three decimal places;
- allow `0.000` through `8.000`;
- use a single step of `0.001`;
- disable keyboard tracking so typing a number does not generate intermediate
  FPGA writes;
- bind to the corresponding Server parameter;
- call `write_registers()` when the user commits a changed value.

The gain controls are independent of the existing channel-mixing slider. The
channel-mixing values must not be reused because they represent error-signal
mixing and are not connected to the CORDIC amplitude path.

## Compatibility and Failure Behavior

- Default gains of `1.0` preserve the existing amplitude and error behavior,
  apart from the added multiplier pipeline latency.
- A gain of `0.0` intentionally suppresses that channel.
- Values above the GUI maximum cannot normally be entered by users; Gateware
  still safely handles every 16-bit CSR value.
- A saturated channel remains at the maximum 25-bit amplitude rather than
  wrapping. Users should lower the corresponding gain if saturation is
  observed.
- Existing amplitude field names and Server-side `4 / CORDIC_GAIN` conversion
  remain unchanged.

## Verification

Automated verification must cover:

1. both gain CSRs reset to Q4.12 unity;
2. unity gains preserve the current A/B ratio and normalized error;
3. changing gain A affects only corrected amplitude A;
4. changing gain B affects only corrected amplitude B;
5. independently chosen gains can balance unequal input amplitudes;
6. over-range products saturate instead of wrapping;
7. Server parameters encode to the expected Q4.12 CSR values;
8. GUI controls expose the required range, precision, defaults, and parameter
   bindings;
9. the relevant Python tests pass and the modified Gateware elaborates to
   Verilog.

Full Vivado synthesis, resource utilization, and timing closure remain part of
the subsequent bitstream build.
