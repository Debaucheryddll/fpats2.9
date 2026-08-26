"""Generate a Stage 7 FPGA build tree without overwriting release artifacts."""

import argparse
import sys
import types
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUILD_DIR = PROJECT_ROOT / "gateware" / "stage7_build"

# Gateware generation imports linien_common, whose package initializer creates a
# desktop log directory.  Keep this deterministic and inside the workspace.
build_appdirs = types.ModuleType("appdirs")


class BuildAppDirs:
    def __init__(self, _app_name: str):
        self.user_data_dir = str(PROJECT_ROOT / ".tmp_test_appdirs")


build_appdirs.AppDirs = BuildAppDirs
sys.modules["appdirs"] = build_appdirs

from gateware.fpga_image_helper import get_csrmap
from gateware.hw_platform import Platform
from gateware.linien_module import RootModule


def write_csrmap(root: RootModule, output_path: Path) -> None:
    """Write the generated software/FPGA register contract beside the build."""

    with output_path.open("w", encoding="utf-8", newline="\n") as output:
        output.write("csr_constants = {\n")
        for bank_name, value in root.linien.csrbanks.constants:
            output.write(
                f"    {bank_name + '_' + value.name!r}: {value.value.value},\n"
            )
        output.write("}\n\n")

        output.write("csr = {\n")
        for name, register, map_address, register_address, size, writable in get_csrmap(
            root.linien.csrbanks.banks
        ):
            output.write(
                f"    {name + '_' + register!r}: "
                f"({map_address}, 0x{register_address:03x}, {size}, {writable}),\n"
            )
        output.write("}\n")
        output.write(f"states = {root.linien.state_names!r}\n")
        output.write(f"signals = {root.linien.signal_names!r}\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", type=Path, default=DEFAULT_BUILD_DIR)
    args = parser.parse_args()

    build_dir = args.build_dir.resolve()
    build_dir.mkdir(parents=True, exist_ok=True)

    platform = Platform()
    root = RootModule(platform)
    write_csrmap(root, build_dir / "generated_csrmap.py")

    platform.add_source_dir(PROJECT_ROOT / "gateware" / "verilog")
    platform.build(
        root,
        build_name="top",
        build_dir=build_dir,
        run=False,
    )
    print(f"Generated Stage 7 FPGA build inputs in {build_dir}")


if __name__ == "__main__":
    main()
