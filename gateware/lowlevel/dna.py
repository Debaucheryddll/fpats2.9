# This file is part of Linien and based on redpid.
#
# Copyright (C) 2016-2024 Linien Authors (https://github.com/linien-org/linien#license)
#
# Linien is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Linien is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Linien.  If not, see <http://www.gnu.org/licenses/>.

from migen import (
    Cat,
    ClockDomainsRenamer,
    ClockSignal,
    If,
    Instance,
    Module,
    Signal,
)
from migen.genlib.cdc import MultiReg
from misoc.interconnect.csr import AutoCSR, CSRStatus


class _DNAReader(Module):
    def __init__(self, version=0b1000001):
        n = 64
        self.value = Signal(n, reset=version << 57)
        self.done = Signal()

        do = Signal()
        cnt = Signal(max=2 * n + 1)

        self.specials += Instance(
            "DNA_PORT",
            i_DIN=self.value[-1],
            o_DOUT=do,
            i_CLK=ClockSignal(),
            i_READ=cnt < 2,
            i_SHIFT=1,
        )

        self.sync += [
            If(
                cnt < 2 * n,
                cnt.eq(cnt + 1),
                If(cnt[0], self.value.eq(Cat(do, self.value))),
            ).Else(self.done.eq(1))
        ]


class DNA(Module, AutoCSR):
    def __init__(self, version=0b1000001):
        n = 64
        self.dna = CSRStatus(n, reset=version << 57, name="dna")

        # DNA_PORT on 7-series devices requires a clock period of at least
        # 10 ns.  Read it in the existing ~8.33 MHz sys_slow domain instead
        # of the 125 MHz sys domain, then transfer the completed, stable word
        # back through two-stage synchronizers for CSR access.
        reader = ClockDomainsRenamer("sys_slow")(_DNAReader(version=version))
        self.submodules.reader = reader

        value_sys = Signal(n)
        done_sys = Signal()
        self.specials += [
            MultiReg(reader.value, value_sys, "sys"),
            MultiReg(reader.done, done_sys, "sys"),
        ]
        self.sync += If(done_sys, self.dna.status.eq(value_sys))
