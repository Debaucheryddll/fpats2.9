Stage 15 error-to-time calibration deployment

Installs the 2026-08-26 linear timing calibration:

  delta_t_fs = error_E * (1000 / 1.5069)

The valid normalized error range is [-1, +1], mapping to approximately
[-663.614, +663.614] fs. The Kalman filter continues to receive calibrated
time in femtoseconds and A+B amplitude for dynamic measurement-noise
selection. The estimated Kalman time is converted back through the same
calibration before entering the FPGA PID Q10 error input.

Only timing_calibration.py is replaced. Gateware, csrmap.py, the Stage 12
causal main-pulse window, and the Stage 13/14 CSV recorder are not replaced.

