# Stage 9.2 ADC clock recovery diagnostic candidate

This package is for a non-destructive board test before installation.

## Changes

- Keeps the legacy housekeeping ID at `0x40000000`; expected value: `0x1`.
- Adds an always-on clock diagnostic register at `0x40000004`.
- Holds the ADC PLL in reset for 4096 PS-clock cycles after configuration.
- Retries the PLL reset if it has not locked after approximately 8.4 ms.

## Clock status register

`0x40000004` is a three-bit register:

- bit 0: raw ADC input clock activity detected
- bit 1: ADC PLL locked
- bit 2: PLL reset/retry asserted

After waiting one second following `fpgautil`, the expected healthy value is
`0x3`. Values `0x4` through `0x7` can occur briefly while reset is asserted.

## SHA-256

- `gateware_stage9_2_clock_recovery.bin`: `640953e07b08ca7d26318c2b4a6628f8647ca555f57eff55b7580b8752360518`
- `csrmap.py`: `5ac6dffb83391ea817d4f9994e31b1cc9387772a5246f3f3b5adfc68f9e97e43`

The CSR map is unchanged from Stage 8/9.1 because the new diagnostic register
belongs to the separate housekeeping address space.

## Qualification status

Vivado completed bitstream generation with no DRC errors and no routing
errors. The pre-existing 125 MHz amplitude-smoothing path still has negative
setup slack (`WNS = -0.704 ns`), so this image is a diagnostic candidate and
must not replace the installed image until the manual address test succeeds.
