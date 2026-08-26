Stage 14 Kalman monotonic elapsed-time extension

Adds two automatically generated CSV fields:

  elapsed_s
    Seconds elapsed since this Kalman CSV recording started. It is derived
    from time.monotonic_ns(), so changing UTC/system time cannot make it jump.

  sample_index
    Zero-based attempted-sample index. Missing numbers expose queue drops.

timestamp_utc is retained for human reference, but elapsed_s must be used for
duration and time-axis calculations.

This deployment replaces only kalman_runtime_recorder.py. Stage 12 gateware,
csrmap.py, tracker logic, and acquisition code are not replaced.
