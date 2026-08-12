# GUI A/B Amplitude Status Display Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add scalar A/B amplitude values below the existing Power A/B values in the Runtime status panel without changing plots.

**Architecture:** Add a small pure formatting helper, two label/value pairs in `main_window.ui`, and two Server-field reads in `MainWindow.update_status_values()`. Existing power conversion and `plot_widget.py` remain unchanged.

**Tech Stack:** Python, PyQt5 Designer XML, pytest, XML parsing.

---

### Task 1: Specify amplitude formatting and UI contract

**Files:**
- Create: `tests/test_gui_amplitude_status_display.py`
- Create: `linien-gui/linien_gui/amplitude_display.py`
- Modify: `linien-gui/linien_gui/ui/main_window.ui`
- Modify: `linien-gui/linien_gui/ui/main_window.py`

- [ ] **Step 1: Write failing tests**

Require a formatter with:

```python
assert format_amplitude_value(123.45678) == "123.457"
assert format_amplitude_value(None) == "-"
assert format_amplitude_value(float("nan")) == "-"
assert format_amplitude_value(-1) == "-"
```

Parse `main_window.ui` and require:

```text
Power A (mW) row
Amplitude A (a.u.) row
Power B (mW) row
Amplitude B (a.u.) row
```

Require value labels named `amplitudeAValueLabel` and
`amplitudeBValueLabel`. Check `main_window.py` reads
`amplitude_signal_a/b` and assigns the formatted values to those labels.

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m pytest tests/test_gui_amplitude_status_display.py -q
```

Expected: failure because the formatter and amplitude labels do not exist.

### Task 2: Implement the scalar status display

**Files:**
- Create: `linien-gui/linien_gui/amplitude_display.py`
- Modify: `linien-gui/linien_gui/ui/main_window.ui`
- Modify: `linien-gui/linien_gui/ui/main_window.py`

- [ ] **Step 1: Implement the pure formatter**

Convert values to `float`, reject conversion failures, non-finite values, and
negative values, then return `f"{value:.3f}"`.

- [ ] **Step 2: Add the two UI rows**

Insert `Amplitude A (a.u.):` immediately after Power A and
`Amplitude B (a.u.):` immediately after Power B. Shift only the subsequent
Runtime status grid row numbers.

- [ ] **Step 3: Bind Server values**

Add label annotations, read:

```python
amplitude_signal_a = to_plot.get("amplitude_signal_a")
amplitude_signal_b = to_plot.get("amplitude_signal_b")
```

and call the pure formatter for the two new value labels.

- [ ] **Step 4: Run focused tests and verify GREEN**

Run the focused pytest file and require all cases to pass.

### Task 3: Verify GUI integration

**Files:**
- Test: `tests/test_gui_amplitude_status_display.py`
- Verify unchanged: `linien-gui/linien_gui/ui/plot_widget.py`

- [ ] **Step 1: Compile the PyQt UI**

Run `uic.loadUiType()` with the GUI module paths configured and require success.

- [ ] **Step 2: Compile modified Python**

Run `python -m py_compile` on the formatter, main window, and focused test.

- [ ] **Step 3: Run related Server/GUI tests**

Run the amplitude acquisition, gain configuration, and new GUI status tests.

- [ ] **Step 4: Confirm scope**

Run `git diff --check` and confirm no diff exists for `plot_widget.py`.
