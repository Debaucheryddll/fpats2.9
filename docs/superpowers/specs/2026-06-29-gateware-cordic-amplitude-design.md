# Gateware CORDIC Amplitude Design

## Goal

Replace the power-like `I^2 + Q^2` values currently produced for channels A and B
with values proportional to the signal amplitudes `sqrt(I^2 + Q^2)`, and use those
amplitudes in the normalized error calculation.

## Scope

The initial change was limited to gateware. The follow-up CSR/server migration
renames the exported measurements to `amplitude_signal`, applies the CORDIC
scale correction on the server, and leaves GUI rendering as a separate change.

## Data Path

`ErrorSignalCalculator` will instantiate two identical circular vector-mode
CORDIC pipelines:

```text
(i_a >> 2, q_a >> 2) -> CORDIC A -> amplitude_a_raw
(i_b >> 2, q_b >> 2) -> CORDIC B -> amplitude_b_raw
```

Both CORDICs use:

- the calculator's existing width (25 bits in the top-level design);
- `stages=width`;
- `guard=2`;
- `eval_mode="pipelined"`;
- `cordic_mode="vector"`;
- `func_mode="circular"`.

The two-bit input shift guarantees headroom for every possible signed 25-bit
I/Q pair. With CORDIC gain `G ~= 1.646760258`, each raw output represents:

```text
amplitude_raw ~= (G / 4) * sqrt(I^2 + Q^2)
```

No gain-correction multiplier is added to the FPGA. The common `G / 4` factor
cancels in the normalized error:

```text
E = (amplitude_a_raw - amplitude_b_raw)
    / (amplitude_a_raw + amplitude_b_raw)
```

Software can recover input-scale amplitude later with:

```text
amplitude ~= amplitude_raw * 4 / G
          ~= amplitude_raw * 2.42901174
```

## Outputs and Server Scale

The exported gateware outputs are:

- `amplitude_signal_a_out`;
- `amplitude_signal_b_out`;
- `amplitude_signal_out`;
- their corresponding CSR status registers.

The raw CSRs contain smoothed CORDIC magnitudes. The server restores the
pre-CORDIC I/Q scale using `raw * 4 / G`, then publishes
`amplitude_signal`, `amplitude_signal_a`, and `amplitude_signal_b`.

## Error and Startup Behavior

The existing divider, denominator threshold, noise-floor threshold, output
clamping, and smoothing structure remain in place. During the initial CORDIC
pipeline fill, zero outputs naturally keep the error at zero. Both channels
have identical latency, so A and B remain aligned.

## Verification

RTL simulation will verify:

1. A/B outputs follow `sqrt(I^2 + Q^2)` ratios in all four quadrants.
2. The normalized error uses amplitudes, including positive, negative, and
   equal-amplitude cases.
3. A 10 dB amplitude difference gives the amplitude-domain normalized error,
   not the old power-domain result.
4. Maximum signed I/Q inputs do not overflow the shifted CORDIC inputs or
   produce a negative magnitude.
5. Existing divider and output interfaces continue to elaborate.
