"""Generate the Stage 9.5 PS-clock bypass diagnostic build tree."""

import argparse
import sys
import types
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUILD_DIR = (
    PROJECT_ROOT / "gateware" / "stage9_5_ps_clock_bypass_build"
)

build_appdirs = types.ModuleType("appdirs")


class BuildAppDirs:
    def __init__(self, _app_name: str):
        self.user_data_dir = str(PROJECT_ROOT / ".tmp_test_appdirs")


build_appdirs.AppDirs = BuildAppDirs
sys.modules["appdirs"] = build_appdirs

from scripts.generate_stage7_fpga_build import write_csrmap
from gateware.hw_platform import Platform
from gateware.linien_module import RootModule


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", type=Path, default=DEFAULT_BUILD_DIR)
    args = parser.parse_args()

    build_dir = args.build_dir.resolve()
    build_dir.mkdir(parents=True, exist_ok=True)

    platform = Platform()
    root = RootModule(platform, diagnostic_pll_from_ps=True)
    write_csrmap(root, build_dir / "generated_csrmap.py")

    platform.add_source_dir(PROJECT_ROOT / "gateware" / "verilog")
    platform.build(
        root,
        build_name="top",
        build_dir=build_dir,
        run=False,
    )
    print(f"Generated Stage 9.5 PS-clock bypass inputs in {build_dir}")


if __name__ == "__main__":
    main()
