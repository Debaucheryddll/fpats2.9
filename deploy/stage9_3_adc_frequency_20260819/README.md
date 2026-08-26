# Stage 9.3 raw ADC frequency diagnostic

This candidate measures the raw ADC clock without relying on the ADC PLL.
It must be loaded manually from `/tmp`; do not install it over the active
Linien image before the diagnostic readings have been reviewed.

## Housekeeping registers

- `0x40000000`: legacy ID, expected `0x1`
- `0x40000004`: clock status
  - bit 0: raw ADC activity
  - bit 1: ADC PLL locked
  - bit 2: PLL reset/retry asserted
  - bit 3: frequency measurement valid
- `0x40000008`: ADC edge count bits 23:16
- `0x4000000c`: ADC edge count bits 15:8
- `0x40000010`: ADC edge count bits 7:0

The measurement window is exactly `2**20` PS FCLK0 cycles. With PS FCLK0
and the ADC input both at 125 MHz, the combined 24-bit result should be close
to `0x100000` (1,048,576).

After one second, a working raw 125 MHz clock with an unlocked PLL should
normally report status `0x9`; a fully healthy clock and PLL should report
`0xb`.

## SHA-256

- `gateware_stage9_3_adc_frequency.bin`: `69dfbdcce7cb2e24df24dd92c263538a05d88b5fd1f2514bc08affbeb160c8a2`
- `csrmap.py`: `5ac6dffb83391ea817d4f9994e31b1cc9387772a5246f3f3b5adfc68f9e97e43`

Vivado generated the bitstream with zero DRC errors and zero routing errors.
The pre-existing 125 MHz application path still has negative setup slack
(`WNS = -0.878 ns`), so this remains a diagnostic-only image.
