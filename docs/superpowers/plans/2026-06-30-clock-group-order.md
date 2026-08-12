# Clock Group Constraint Ordering Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Emit the asynchronous clock-group constraint only after both clock-defining XDC files have been read.

**Architecture:** Move `set_clock_groups` into a dedicated XDC file and read
that file after the PS7 XDC. Do not execute `set_clock_groups` as direct
pre-synthesis Tcl because no design is open until `synth_design` starts.

**Tech Stack:** Python, Migen Xilinx platform/toolchain, pytest, Vivado Tcl/XDC generation.

---

### Task 1: Reproduce the command-order defect

**Files:**
- Create: `tests/test_clock_group_constraint_order.py`
- Inspect: `gateware/hw_platform.py`

- [ ] **Step 1: Write a failing test**

Instantiate `Platform`, call `do_finalize(None)`, and require:

```python
commands = platform.toolchain.pre_synthesis_commands
read_index = next(i for i, cmd in enumerate(commands) if cmd.startswith("read_xdc -ref"))
    group_xdc_index = next(
        i for i, cmd in enumerate(commands)
        if cmd == "read_xdc ../verilog/linien_clock_groups.xdc"
    )
    assert read_index < group_xdc_index
assert not any(
    "set_clock_groups" in command
    for command in platform.constraint_manager.platform_commands
)
```

- [ ] **Step 2: Run the focused test and verify RED**

Run:

```powershell
python -m pytest tests/test_clock_group_constraint_order.py -q
```

Expected: fail because the dedicated clock-group XDC is not read.

### Task 2: Move the constraint to pre-synthesis Tcl

**Files:**
- Modify: `gateware/hw_platform.py:170-188`
- Create: `gateware/verilog/linien_clock_groups.xdc`
- Test: `tests/test_clock_group_constraint_order.py`

- [ ] **Step 1: Implement the minimal source change**

Append this command immediately after the PS7 XDC read:

```python
self.toolchain.pre_synthesis_commands.append(
    "read_xdc ../verilog/linien_clock_groups.xdc"
)
```

Remove the `self.add_platform_command("set_clock_groups ...")` block from
`do_finalize()`. Keep `add_period_constraint(clk125.p, 8)` unchanged. Put the
clock-group command in the new XDC file.

- [ ] **Step 2: Run the focused test and verify GREEN**

Run the focused pytest file and require all assertions to pass.

- [ ] **Step 3: Run static verification**

Run:

```powershell
python -m py_compile gateware/hw_platform.py tests/test_clock_group_constraint_order.py
git diff --check
```

- [ ] **Step 4: Verify the expected generated Tcl order**

Inspect the pre-synthesis command list and require this order:

```text
read_xdc -ref ...system_processing_system7_0_0.xdc
read_xdc ../verilog/linien_clock_groups.xdc
```

The next full FPGA build must regenerate `top.tcl` and confirm those commands
appear after `read_xdc top.xdc` and before `synth_design`.
