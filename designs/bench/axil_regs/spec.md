# axil_regs: AXI4-Lite register block

## Register map
Bits 3:2 of the address select a 32-bit register: 0 is CTRL (read/write), 1 is STATUS (read only, returns the `status`
input in its low byte and zeros above it), 2 is SCRATCH (read/write) and 3 is COUNT (read only, counts accepted writes to
any address, including rejected ones).

## Write channel
Address and data are accepted together. `awready` and `wready` go high in the same cycle, combinationally, when `awvalid`
and `wvalid` are both high and the response register is free, meaning `bvalid` is low or `bready` is high. Byte lane `i`
is written only when `wstrb[i]` is set. The write updates its register on the next clock edge.

## Write response
`bvalid` is set on the clock edge that accepts a write and stays high until `bready`. If a new write is accepted in the
cycle where the old response is taken, `bvalid` stays high for the new one. `bresp` is SLVERR (2'b10) for a write to
STATUS and OKAY (2'b00) for every other address, including COUNT.

## Start pulse
`start` is high for one cycle after a write to CTRL that has `wstrb[0]` and bit 0 of `wdata` set.

## Read channel
`arready` goes high combinationally when `arvalid` is high and the read register is free, meaning `rvalid` is low or
`rready` is high. `rdata`, `rresp` and `rvalid` are registered; `rvalid` stays high until `rready`. Every read answers
OKAY.

## Reset
Synchronous, active low. All registers and both valid bits go to zero.
