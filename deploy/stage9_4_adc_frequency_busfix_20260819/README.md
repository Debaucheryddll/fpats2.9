# Stage 9.4 ADC frequency diagnostic with housekeeping bus fix

Stage 9.3 exposed a legacy `Sys2CSR` read-alignment problem: every standalone
`monitor` transaction returned the address-zero ID. Stage 9.4 uses the current
SYS address directly for the housekeeping CSR selector while preserving the
legacy main Linien CSR path.

## Register map

- `0x40000000`: legacy ID, expected `0x1`
- `0x40000004`: clock status (`bit0=raw activity`, `bit1=PLL locked`,
  `bit2=PLL reset`, `bit3=frequency valid`)
- `0x40000008`: edge count bits 23:16
- `0x4000000c`: edge count bits 15:8
- `0x40000010`: edge count bits 7:0

The measurement window is `2**20` PS FCLK0 cycles. If FCLK0 and the raw ADC
input are both 125 MHz, the combined edge count should be close to `0x100000`.

## SHA-256

- `gateware_stage9_4_adc_frequency_busfix.bin`: `78f7b1fe3e124ef094879e8df9694d329ab7ed58c187ac1443285cbef1b34276`
- `csrmap.py`: `5ac6dffb83391ea817d4f9994e31b1cc9387772a5246f3f3b5adfc68f9e97e43`

Vivado produced the bitstream with zero DRC errors and zero routing errors.
The pre-existing application path still has negative setup slack
(`WNS = -0.871 ns`), so this is a diagnostic-only candidate.
