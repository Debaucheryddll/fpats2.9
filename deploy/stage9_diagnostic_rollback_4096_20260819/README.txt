FPATS Stage 9 diagnostic rollback to the last 4096-point server contract.

This package contains only:
  linien_common/common.py
  linien_server/acquisition.py
  linien_server/parameters.py

It intentionally does not contain gateware.bin or csrmap.py. Installing it
therefore preserves the Stage 8 error-spike gateware while restoring the exact
Stage 7 4096-point Python acquisition contract for an A/B diagnosis.
