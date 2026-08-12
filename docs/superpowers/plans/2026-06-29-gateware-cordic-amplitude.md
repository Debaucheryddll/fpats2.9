# Gateware CORDIC Amplitude Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the power-like A/B datapath in `ErrorSignalCalculator` with two overflow-safe pipelined CORDIC magnitude datapaths and calculate the normalized error from their outputs.

**Architecture:** Shift each signed I/Q input right by two bits, feed the two channels to identical circular vector-mode CORDIC pipelines, and use their raw positive `xo` results as common-scaled amplitudes. Reuse the existing smoothing/division logic. The follow-up CSR/server migration renames the outputs to `amplitude_signal*` and restores physical input scale in software with `4/G`.

**Tech Stack:** Python, Migen RTL, MiSoC CSR interfaces, pytest/Migen simulation

---

### Task 1: Add a failing amplitude-domain integration test

**Files:**
- Create: `tests/test_error_signal_cordic_amplitude.py`
- Test: `tests/test_error_signal_cordic_amplitude.py`

- [x] **Step 1: Write the failing test**

Create `tests/test_error_signal_cordic_amplitude.py`:

```python
import sys
import types

from migen import Signal
from migen.sim import run_simulation


def _install_misoc_csr_stub():
    try:
        __import__("misoc.interconnect.csr")
        return
    except ImportError:
        pass

    misoc = types.ModuleType("misoc")
    interconnect = types.ModuleType("misoc.interconnect")
    csr = types.ModuleType("misoc.interconnect.csr")

    class AutoCSR:
        pass

    class CSRStatus:
        def __init__(self, size, name=None, reset=0):
            self.status = Signal(size, reset=reset, name=f"{name}_status")

    csr.AutoCSR = AutoCSR
    csr.CSRStatus = CSRStatus
    interconnect.csr = csr
    misoc.interconnect = interconnect
    sys.modules["misoc"] = misoc
    sys.modules["misoc.interconnect"] = interconnect
    sys.modules["misoc.interconnect.csr"] = csr


_install_misoc_csr_stub()

from gateware.logic.errorsignalcalculator_1 import ErrorSignalCalculator


WIDTH = 25
FRACTIONAL_BITS = 10
SETTLE_CYCLES = 240


def _simulate_static(ia, qa, ib, qb):
    dut = ErrorSignalCalculator(width=WIDTH, fractional_bits=FRACTIONAL_BITS)
    result = {}

    def bench():
        yield dut.i_a.eq(ia)
        yield dut.q_a.eq(qa)
        yield dut.i_b.eq(ib)
        yield dut.q_b.eq(qb)
        for _ in range(SETTLE_CYCLES):
            yield
        result["amplitude_a"] = yield dut.power_signal_a_out
        result["amplitude_b"] = yield dut.power_signal_b_out
        result["error"] = yield dut.out_e

    run_simulation(dut, bench())
    return result


def test_outputs_and_error_use_amplitude_not_power():
    result = _simulate_static(1_200_000, 1_600_000, 0, 1_000_000)

    assert result["amplitude_a"] > 0
    assert result["amplitude_b"] > 0
    assert abs(result["amplitude_a"] / result["amplitude_b"] - 2.0) < 0.002
    error = result["error"] / (2**FRACTIONAL_BITS)
    assert abs(error - 1.0 / 3.0) < 0.002


def test_ten_db_amplitude_difference_uses_amplitude_domain_error():
    result = _simulate_static(3_162_278, 0, 1_000_000, 0)

    expected = (10 ** (10 / 20) - 1) / (10 ** (10 / 20) + 1)
    error = result["error"] / (2**FRACTIONAL_BITS)
    assert abs(error - expected) < 0.003


def test_amplitude_is_quadrant_invariant():
    result = _simulate_static(3_000_000, 4_000_000, -3_000_000, -4_000_000)

    assert abs(result["amplitude_a"] - result["amplitude_b"]) <= 2
    assert abs(result["error"]) <= 1


def test_full_scale_iq_does_not_overflow_magnitude():
    full_scale = (1 << (WIDTH - 1)) - 1
    result = _simulate_static(full_scale, full_scale, 0, 0)

    assert 0 < result["amplitude_a"] < (1 << (WIDTH - 1))
    assert result["amplitude_b"] == 0
```

- [x] **Step 2: Run the test to verify it fails**

Run:

```powershell
$env:PYTHONPATH="E:\fpats_2.9_backup\.tmp_migen_test;E:\fpats_2.9_backup"
D:\anaconda\python.exe -m pytest tests\test_error_signal_cordic_amplitude.py -v
```

Expected: FAIL because the current implementation produces truncated
`I^2 + Q^2` values and a power-domain error.

### Task 2: Replace the power calculation with two CORDIC pipelines

**Files:**
- Modify: `gateware/logic/errorsignalcalculator_1.py`
- Test: `tests/test_error_signal_cordic_amplitude.py`

- [x] **Step 1: Import and instantiate the CORDIC cores**

Import `Cordic` and create `cordic_a` and `cordic_b` with:

```python
Cordic(
    width=width,
    stages=width,
    guard=2,
    eval_mode="pipelined",
    cordic_mode="vector",
    func_mode="circular",
)
```

- [x] **Step 2: Add overflow-safe I/Q scaling**

Drive each CORDIC from the corresponding signed input shifted right by two:

```python
self.cordic_a.xi.eq(self.i_a >> 2)
self.cordic_a.yi.eq(self.q_a >> 2)
self.cordic_a.zi.eq(0)
self.cordic_b.xi.eq(self.i_b >> 2)
self.cordic_b.yi.eq(self.q_b >> 2)
self.cordic_b.zi.eq(0)
```

Capture each `xo` in an unsigned magnitude signal. Both channels have identical
latency and a common `G/4` scale.

- [x] **Step 3: Feed amplitudes into the existing datapath**

Replace all uses of `mag_a_scaled` and `mag_b_scaled` in the numerator,
denominator, smoothing, and A/B output paths with the CORDIC magnitude signals.
Remove the four squarers, wide power adders, and high-bit truncation logic.

- [x] **Step 4: Run the focused test**

Run the command from Task 1. Expected: all focused CORDIC amplitude tests PASS.

### Task 3: Verify interfaces and regressions

**Files:**
- Modify if required: `tests/test_error_signal_cordic_amplitude.py`
- Verify: `gateware/logic/errorsignalcalculator_1.py`

- [x] **Step 1: Check source formatting and elaboration**

Run:

```powershell
git diff --check
D:\anaconda\python.exe -m pytest tests\test_error_signal_cordic_amplitude.py -v
```

Expected: no whitespace errors; focused test passes.

- [x] **Step 2: Inspect the final diff**

Run:

```powershell
git diff -- gateware/logic/errorsignalcalculator_1.py tests/test_error_signal_cordic_amplitude.py
```

Confirm that no server, GUI, CSR-map, or unrelated gateware files changed.

- [x] **Step 3: Record limitations**

Report that the raw output scale is `G/4`, the server applies `4/G`, GUI
rendering remains a separate change, and a fresh FPGA bitstream build is still
required before hardware use.
