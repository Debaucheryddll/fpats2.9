Stage 13 server-side Kalman runtime CSV recording

Scope:
- Automatically starts a new CSV when the TPFC Kalman tracker starts.
- Stops and flushes the CSV when the tracker stops.
- Uses a bounded queue and background writer so file I/O does not block Kalman.
- Adds an RPC status query: get_kalman_runtime_recording_status().
- Does not replace Stage 12 gateware.bin, csrmap.py, acquisition.py, or registers.py.

Output:
  /data/testdata/kalman_runtime_YYYYMMDD_HHMMSS_microseconds.csv

CSV columns:
  timestamp_utc,error_e,amplitude_ab_counts,kalman_input_dt_fs,
  kalman_estimated_dt_fs,kalman_uncertainty_fs,measurement_mode,
  observation_valid,observation_reason

The installer creates a rollback directory under:
  /root/FPATS_before_kalman_runtime_csv_XXXXXX
