"""Cycle-level checks for the gap-free HP0 write engine."""

import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(PROJECT_ROOT))

from migen.sim import passive, run_simulation

from gateware.lowlevel.continuous_capture import ContinuousCapture


def test_continuous_capture_writes_every_sample_in_order_with_backpressure():
    dut = ContinuousCapture()
    written_words = []
    write_addresses = []

    def stimulus():
        yield dut.sample_count.storage.eq(64)
        yield dut.base_address.storage.eq(0x01000000)
        yield dut.start.re.eq(1)
        yield
        yield dut.start.re.eq(0)

        value = 0
        for cycle in range(2000):
            valid = cycle % 8 == 0 and value < 64
            yield dut.sample_valid.eq(valid)
            yield dut.sample_data.eq(value)
            if valid:
                value += 1
            if (yield dut.status.status) & 0b00010:
                break
            yield
        assert value == 64
        assert (yield dut.samples_accepted.status) == 64
        assert (yield dut.samples_written.status) == 64
        assert (yield dut.status.status) == 0b00010

    @passive
    def axi_slave():
        response_pending = False
        cycle = 0
        while True:
            yield dut.axi.awready.eq(1)
            # Periodic stalls exercise the FIFO and stable WDATA behavior.
            yield dut.axi.wready.eq((cycle % 5) != 2)
            yield dut.axi.bresp.eq(0)
            yield dut.axi.bvalid.eq(response_pending)

            if (yield dut.axi.awvalid) and (yield dut.axi.awready):
                write_addresses.append((yield dut.axi.awaddr))
            w_fire = (yield dut.axi.wvalid) and (yield dut.axi.wready)
            if w_fire:
                written_words.append((yield dut.axi.wdata))
                if (yield dut.axi.wlast):
                    response_pending = True
            if response_pending and (yield dut.axi.bready):
                response_pending = False
            cycle += 1
            yield

    run_simulation(dut, [stimulus(), axi_slave()], clocks={"sys": 8})
    assert written_words == list(range(64))
    assert write_addresses == [
        0x01000000,
        0x01000080,
        0x01000100,
        0x01000180,
    ]
