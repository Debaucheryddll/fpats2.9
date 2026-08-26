Stage 12 - main-pulse threshold/window error calculation
Date: 2026-08-25

This bundle deploys the FPGA and board-side server files required for:

1. Detecting a main pulse when A+B crosses a configurable high threshold.
2. Opening a configurable causal time window starting at that crossing.
3. Updating the normalized error signal only for valid samples in that window.

Default settings:
- Main-pulse threshold: 200 counts
- Main-pulse window: 16.0 us (2000 cycles at 125 MHz)

FPGA timing signoff:
- WNS: +0.003 ns
- TNS: 0.000 ns
- Setup/hold failing endpoints: 0

The installer verifies every payload hash, creates a timestamped backup under
/root, rolls back automatically on failure, reloads systemd, and starts the
linien-server service.

The Windows GUI changes remain in the workspace source tree. Restart the GUI
from this workspace to make the two new controls visible.

