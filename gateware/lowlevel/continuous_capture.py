# This file is part of Linien.

"""Gap-free semantic Scope capture into PS DDR through AXI HP0.

The normal Scope BRAM remains unchanged.  This block accepts the already
decimated four-lane Scope stream, packs one sample from every lane into one
64-bit word and writes an exact, software-selected number of words to a
reserved DDR buffer.  Only one AXI burst is outstanding at a time; a small
FIFO absorbs HP0 back-pressure without changing the sample cadence.
"""

from migen import (
    Cat,
    FSM,
    If,
    Module,
    NextState,
    NextValue,
    Record,
    ResetInserter,
    Signal,
)
from migen.genlib.fifo import SyncFIFOBuffered
from misoc.interconnect.csr import AutoCSR, CSRStatus, CSRStorage


HP0_AXI_LAYOUT = [
    ("awid", 6),
    ("awaddr", 32),
    ("awlen", 4),
    ("awsize", 3),
    ("awburst", 2),
    ("awlock", 2),
    ("awcache", 4),
    ("awprot", 3),
    ("awqos", 4),
    ("awvalid", 1),
    ("awready", 1),
    ("wid", 6),
    ("wdata", 64),
    ("wstrb", 8),
    ("wlast", 1),
    ("wvalid", 1),
    ("wready", 1),
    ("bid", 6),
    ("bresp", 2),
    ("bvalid", 1),
    ("bready", 1),
]


class ContinuousCapture(Module, AutoCSR):
    """Write a finite, gap-free stream of 64-bit samples to DDR."""

    BURST_WORDS = 16
    BYTES_PER_WORD = 8
    BURST_BYTES = BURST_WORDS * BYTES_PER_WORD

    def __init__(self):
        self.sample_valid = Signal()
        self.sample_data = Signal(64)
        self.axi = Record(HP0_AXI_LAYOUT)

        # The server always uses the reserved region beginning at 0x01000000.
        # Keeping the address programmable makes the hardware independently
        # testable while the server enforces the safe range.
        self.base_address = CSRStorage(32, reset=0x01000000)
        self.sample_count = CSRStorage(20, reset=81920)
        self.start = CSRStorage(1)
        self.status = CSRStatus(5)
        self.samples_accepted = CSRStatus(20)
        self.samples_written = CSRStatus(20)

        busy = Signal(reset=0)
        done = Signal(reset=0)
        overflow = Signal(reset=0)
        axi_error = Signal(reset=0)
        capture_active = Signal(reset=0)
        accepted_count = Signal(20)
        written_count = Signal(20)
        target_count = Signal(20)
        write_address = Signal(32)
        beat_count = Signal(4)

        self.comb += [
            self.status.status.eq(
                Cat(busy, done, overflow, axi_error, capture_active)
            ),
            self.samples_accepted.status.eq(accepted_count),
            self.samples_written.status.eq(written_count),
        ]

        self.submodules.fifo = fifo = ResetInserter()(
            SyncFIFOBuffered(64, 512)
        )
        self.comb += [
            fifo.reset.eq(self.start.re),
            fifo.din.eq(self.sample_data),
            fifo.we.eq(capture_active & self.sample_valid & fifo.writable),
        ]

        self.sync += [
            If(
                self.start.re,
                busy.eq(1),
                done.eq(0),
                overflow.eq(0),
                axi_error.eq(0),
                capture_active.eq(1),
                accepted_count.eq(0),
                written_count.eq(0),
                target_count.eq(self.sample_count.storage),
                write_address.eq(self.base_address.storage),
            ).Elif(
                capture_active & self.sample_valid,
                If(
                    fifo.writable,
                    accepted_count.eq(accepted_count + 1),
                    If(
                        accepted_count + 1 >= target_count,
                        capture_active.eq(0),
                    ),
                ).Else(
                    overflow.eq(1),
                    capture_active.eq(0),
                ),
            )
        ]

        # Constant AXI3 attributes for 16 x 64-bit incrementing writes.
        self.comb += [
            self.axi.awid.eq(0),
            self.axi.awaddr.eq(write_address),
            self.axi.awlen.eq(self.BURST_WORDS - 1),
            self.axi.awsize.eq(3),
            self.axi.awburst.eq(1),
            self.axi.awlock.eq(0),
            self.axi.awcache.eq(0),
            self.axi.awprot.eq(0),
            self.axi.awqos.eq(0),
            self.axi.wid.eq(0),
            self.axi.wdata.eq(fifo.dout),
            self.axi.wstrb.eq(0xFF),
        ]

        self.submodules.writer = writer = FSM(reset_state="IDLE")
        writer.act(
            "IDLE",
            If(
                self.start.re & (self.sample_count.storage != 0),
                NextState("WAIT_DATA"),
            ),
        )
        writer.act(
            "WAIT_DATA",
            If(
                overflow,
                NextValue(busy, 0),
                NextValue(done, 1),
                NextState("IDLE"),
            ).Elif(
                fifo.level >= self.BURST_WORDS,
                NextState("WRITE_ADDRESS"),
            ),
        )
        writer.act(
            "WRITE_ADDRESS",
            self.axi.awvalid.eq(1),
            If(
                self.axi.awready,
                NextValue(beat_count, 0),
                NextState("WRITE_DATA"),
            ),
        )
        writer.act(
            "WRITE_DATA",
            self.axi.wvalid.eq(fifo.readable),
            self.axi.wlast.eq(beat_count == self.BURST_WORDS - 1),
            fifo.re.eq(self.axi.wready & fifo.readable),
            If(
                self.axi.wready & fifo.readable,
                NextValue(written_count, written_count + 1),
                If(
                    beat_count == self.BURST_WORDS - 1,
                    NextState("WRITE_RESPONSE"),
                ).Else(NextValue(beat_count, beat_count + 1)),
            ),
        )
        writer.act(
            "WRITE_RESPONSE",
            self.axi.bready.eq(1),
            If(
                self.axi.bvalid,
                If(self.axi.bresp != 0, NextValue(axi_error, 1)),
                If(
                    written_count >= target_count,
                    NextValue(busy, 0),
                    NextValue(done, 1),
                    NextState("IDLE"),
                ).Else(
                    NextValue(write_address, write_address + self.BURST_BYTES),
                    NextState("WAIT_DATA"),
                ),
            ),
        )
