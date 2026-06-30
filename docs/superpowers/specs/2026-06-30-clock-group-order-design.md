# Clock Group Constraint Ordering Design

## Goal

Ensure Vivado applies the intended asynchronous clock relationship between the
external ADC clock family (`clk125_p` and its generated clocks) and the PS7
fabric clock (`clk_fpga_0`).

## Root Cause

The generated build script currently executes:

```tcl
read_xdc top.xdc
read_xdc -ref processing_system7_v5_4_processing_system7 \
    ../verilog/system_processing_system7_0_0.xdc
synth_design ...
```

However, generated `top.xdc` places `set_clock_groups` before its own
`create_clock -name clk125_p` command. The PS7 XDC that creates `clk_fpga_0`
has not been read at that point either. Consequently, both clock queries are
empty and Vivado rejects the entire clock-group constraint.

## Considered Approaches

1. Reorder lines only inside generated `top.xdc`. This can create `clk125_p`
   first, but `clk_fpga_0` still does not exist until the next XDC is read.
2. Execute `set_clock_groups` as a pre-synthesis Tcl command after both XDC
   reads. This is selected because both clocks exist and the change persists
   across regenerated build directories.
3. Enter the command manually in the Vivado Tcl console. This can diagnose the
   issue but is not reproducible and can be omitted accidentally on the next
   build.

## Selected Change

`gateware/hw_platform.py` will:

- keep the PS7 `read_xdc -ref ...` command as the first
  `pre_synthesis_commands` entry;
- append `set_clock_groups -asynchronous ...` as the next pre-synthesis
  command;
- remove the existing `add_platform_command()` call that emits
  `set_clock_groups` into `top.xdc`.

The resulting order must be:

```tcl
read_xdc top.xdc
read_xdc -ref processing_system7_v5_4_processing_system7 \
    ../verilog/system_processing_system7_0_0.xdc
set_clock_groups -asynchronous \
    -group [get_clocks -include_generated_clocks clk125_p] \
    -group [get_clocks -include_generated_clocks clk_fpga_0]
synth_design -top top ...
```

## Verification

An automated test will instantiate `Platform` and verify:

- the PS7 XDC read appears before the clock-group command;
- the clock-group command is present exactly once in pre-synthesis commands;
- `do_finalize()` no longer adds `set_clock_groups` to generated platform XDC
  commands.

Static compilation and `git diff --check` will also run. The subsequent Vivado
build must confirm that warnings 12-4739 and 18-4644 disappear and that
`report_clock_interaction` classifies the two clock families as asynchronous.

This fix corrects constraint ordering only. It does not resolve the independent
`clk_2` intra-clock timing violation reported by the current implementation.
