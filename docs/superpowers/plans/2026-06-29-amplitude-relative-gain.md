# A/B Amplitude Relative Gain Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add two GUI-adjustable FPGA amplitude gains, defaulting to unity, and apply them to the CORDIC magnitudes before amplitude reporting and normalized-error calculation.

**Architecture:** Gateware uses two unsigned 16-bit Q4.12 `CSRStorage` values and two pipelined 25-by-16-bit multipliers. Each shifted product is saturated back to 25 bits. Server parameters convert floating-point GUI values to Q4.12 CSR words; the General panel exposes two independent spin boxes.

**Tech Stack:** Migen/MiSoC CSR, Python Server parameters and register mapping, PyQt5 `.ui`, pytest and Migen simulation.

---

### Task 1: Gateware gain behavior

**Files:**
- Modify: `tests/test_error_signal_cordic_amplitude.py`
- Modify: `gateware/logic/errorsignalcalculator_1.py`

- [ ] **Step 1: Add failing Gateware tests**

Extend the CSR stub with `CSRStorage`, make the simulation helper accept Q4.12
gain words, and test:

```python
assert (yield dut.csr_amplitude_gain_a.storage) == 4096
assert (yield dut.csr_amplitude_gain_b.storage) == 4096
```

Use equal physical inputs with `gain_a=4096` and `gain_b=8192`; require the B
amplitude to be twice A and the normalized error to be `-1/3`. Add the mirrored
A-gain case and an over-range case that must saturate rather than wrap.

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m pytest tests/test_error_signal_cordic_amplitude.py -q
```

Expected: failure because `csr_amplitude_gain_a` and
`csr_amplitude_gain_b` do not exist.

- [ ] **Step 3: Implement the Gateware gain pipeline**

Import `CSRStorage`, add two 16-bit Q4.12 CSRs with reset `1 << 12`, multiply
each 25-bit CORDIC magnitude into a 41-bit registered product, shift by 12 into
a 29-bit intermediate, and saturate into a corrected 25-bit magnitude.

Replace raw CORDIC magnitudes with the corrected magnitudes in:

```python
numerator
denominator_wide
smooth_amplitude(...)
```

- [ ] **Step 4: Run Gateware tests and verify GREEN**

Run the focused test file and confirm all unity, independent-gain, balancing,
and saturation cases pass.

### Task 2: Server parameters and CSR writes

**Files:**
- Create: `tests/test_amplitude_gain_configuration.py`
- Modify: `linien-server/linien_server/parameters.py`
- Modify: `linien-server/linien_server/registers.py`
- Modify: `linien-server/linien_server/csrmap.py`

- [ ] **Step 1: Add failing Server tests**

Test that `Parameters()` exposes:

```python
amplitude_gain_a.value == 1.0
amplitude_gain_b.value == 1.0
min == 0.0
max == 8.0
```

Use the existing fake register-writing pattern to require:

```python
err_calc_amplitude_gain_a == round(amplitude_gain_a * 4096)
err_calc_amplitude_gain_b == round(amplitude_gain_b * 4096)
```

Also require the two writable 16-bit CSR names in `csrmap.csr`.

- [ ] **Step 2: Run the Server tests and verify RED**

Expected: missing parameters and CSR entries.

- [ ] **Step 3: Implement Server conversion and mapping**

Add persistent, loggable parameters with defaults `1.0` and range `0.0` to
`8.0`. Add a focused `amplitude_gain_to_raw()` conversion helper and insert the
two converted words into `Registers.write_registers()`.

Update the checked-in CSR map to match the Gateware CSR order and shifted
addresses. Preserve each existing CSR width and access direction.

- [ ] **Step 4: Run Server tests and verify GREEN**

Confirm default, fractional, and independent values map to the correct Q4.12
words.

### Task 3: GUI controls

**Files:**
- Modify: `tests/test_amplitude_gain_configuration.py`
- Modify: `linien-gui/linien_gui/ui/general_panel.ui`
- Modify: `linien-gui/linien_gui/ui/general_panel.py`

- [ ] **Step 1: Add failing GUI contract tests**

Parse `general_panel.ui` and require widgets named
`amplitudeGainASpinBox` and `amplitudeGainBSpinBox` with:

```text
minimum=0.0
maximum=8.0
decimals=3
singleStep=0.001
value=1.0
keyboardTracking=false
```

Require the panel source to bind both Server parameters and provide committed
value-change handlers.

- [ ] **Step 2: Run the GUI contract tests and verify RED**

Expected: both widget names are absent.

- [ ] **Step 3: Add and bind the GUI controls**

Add the two spin boxes to the dual-channel group. Bind them with `param2ui`,
disable keyboard tracking, update the matching parameter on committed
`valueChanged`, and call `control.write_registers()`.

- [ ] **Step 4: Run GUI contract tests and verify GREEN**

Confirm both UI properties and both parameter bindings pass.

### Task 4: Integration verification

**Files:**
- Test: `tests/test_error_signal_cordic_amplitude.py`
- Test: `tests/test_amplitude_gain_configuration.py`
- Test: existing amplitude/Server regression files

- [ ] **Step 1: Run the relevant regression suite**

Run the Gateware, acquisition, Server load-shedding, Kalman, divider, sine
register mapping, and new gain tests.

- [ ] **Step 2: Compile modified Python files**

Use `python -m py_compile` for every modified `.py` file.

- [ ] **Step 3: Elaborate Gateware to Verilog**

Require both gain CSR ports, two full-width multiplication paths, the renamed
amplitude outputs, and successful Verilog conversion.

- [ ] **Step 4: Validate the worktree**

Run `git diff --check`, restore test-generated logs, and confirm no temporary
dependencies or unrelated files are included.

- [ ] **Step 5: Report the bitstream boundary**

State that full Vivado synthesis, DSP utilization, and timing closure will be
verified by the user's subsequent bitstream build.
