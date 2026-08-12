from pathlib import Path

from gateware.hw_platform import Platform


def test_clock_groups_run_after_both_clock_defining_xdcs():
    platform = Platform()
    platform.request("clk125")
    platform.do_finalize(None)

    pre_synthesis_commands = platform.toolchain.pre_synthesis_commands
    ps7_xdc_indices = [
        index
        for index, command in enumerate(pre_synthesis_commands)
        if command.startswith(
            "read_xdc -ref processing_system7_v5_4_processing_system7"
        )
    ]
    clock_group_xdc_indices = [
        index
        for index, command in enumerate(pre_synthesis_commands)
        if command == "read_xdc ../verilog/linien_clock_groups.xdc"
    ]

    assert len(ps7_xdc_indices) == 1
    assert len(clock_group_xdc_indices) == 1
    assert ps7_xdc_indices[0] < clock_group_xdc_indices[0]
    assert not any(
        command.startswith("set_clock_groups")
        for command in pre_synthesis_commands
    )

    generated_xdc_commands = platform.constraint_manager.get_platform_commands()
    assert not any(
        "set_clock_groups" in command
        for command, _substitutions in generated_xdc_commands
    )

    clock_group_xdc = (
        Path(__file__).resolve().parents[1]
        / "gateware"
        / "verilog"
        / "linien_clock_groups.xdc"
    )
    contents = clock_group_xdc.read_text(encoding="utf-8")
    assert "set_clock_groups -asynchronous" in contents
    assert "get_clocks -include_generated_clocks clk125_p" in contents
    assert "get_clocks -include_generated_clocks clk_fpga_0" in contents
