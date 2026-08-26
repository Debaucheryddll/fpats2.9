"""Elaboration checks for the Stage 2 semantic ScopeGen gateware."""

import importlib
import re
import sys
import types

from migen import Signal
from migen.fhdl import verilog
from migen.genlib.record import DIR_M_TO_S, DIR_S_TO_M


def _load_scopegen_with_minimal_misoc(monkeypatch):
    misoc = types.ModuleType("misoc")
    interconnect = types.ModuleType("misoc.interconnect")
    csr = types.ModuleType("misoc.interconnect.csr")

    class AutoCSR:
        pass

    class CSRStorage:
        def __init__(self, size, name=None, reset=0):
            self.storage = Signal(
                size,
                reset=reset,
                name=f"{name}_storage" if name else None,
            )

    csr.AutoCSR = AutoCSR
    csr.CSRStorage = CSRStorage
    interconnect.csr = csr
    misoc.interconnect = interconnect

    pitaya_ps = types.ModuleType("gateware.lowlevel.pitaya_ps")
    pitaya_ps.sys_layout = [
        ("rstn", 1, DIR_M_TO_S),
        ("clk", 1, DIR_M_TO_S),
        ("addr", 32, DIR_M_TO_S),
        ("wdata", 32, DIR_M_TO_S),
        ("sel", 4, DIR_M_TO_S),
        ("wen", 1, DIR_M_TO_S),
        ("ren", 1, DIR_M_TO_S),
        ("rdata", 32, DIR_S_TO_M),
        ("err", 1, DIR_S_TO_M),
        ("ack", 1, DIR_S_TO_M),
    ]

    monkeypatch.setitem(sys.modules, "misoc", misoc)
    monkeypatch.setitem(sys.modules, "misoc.interconnect", interconnect)
    monkeypatch.setitem(sys.modules, "misoc.interconnect.csr", csr)
    monkeypatch.setitem(
        sys.modules, "gateware.lowlevel.pitaya_ps", pitaya_ps
    )
    monkeypatch.delitem(
        sys.modules, "gateware.lowlevel.scopegen", raising=False
    )

    return importlib.import_module("gateware.lowlevel.scopegen").ScopeGen


def test_scopegen_semantic_signal_signedness(monkeypatch):
    scopegen = _load_scopegen_with_minimal_misoc(monkeypatch)(width=25)

    assert tuple(scopegen.signal_in) == (
        scopegen.amplitude_a,
        scopegen.amplitude_b,
        scopegen.error_signal_q10,
        scopegen.auxiliary_signal,
    )
    assert not scopegen.amplitude_a.signed
    assert not scopegen.amplitude_b.signed
    assert scopegen.error_signal_q10.signed
    assert scopegen.auxiliary_signal.signed


def test_scopegen_elaboration_uses_per_channel_bit_alignment(monkeypatch):
    scopegen = _load_scopegen_with_minimal_misoc(monkeypatch)(width=25)

    generated = str(verilog.convert(scopegen, name="scopegen_stage2"))

    assert ".amplitude_a_i(" in generated
    assert ".amplitude_b_i(" in generated
    assert ".error_signal_q10_i(" in generated
    assert ".auxiliary_signal_i(" in generated
    assert re.search(r"amplitude_a_i\([^\n]*\[24:11\]\)", generated)
    assert re.search(r"amplitude_b_i\([^\n]*\[24:11\]\)", generated)
    assert re.search(
        r"error_signal_q10_i\([^\n]*\[13:0\]\)", generated
    )
    assert re.search(
        r"auxiliary_signal_i\([^\n]*\[24:11\]\)", generated
    )
