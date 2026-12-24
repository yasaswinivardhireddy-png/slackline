# dma_ctrl: single-channel DMA controller

## Starting a transfer
On a clock edge with `start` high while idle, the controller captures `src`, `dst` and `len`. If `len` is 0 it stays idle
and pulses `done` on the next cycle without touching memory. `start` is ignored while `busy` is high.

## Copy loop
For every byte the controller issues one read and then one write. It holds `mem_req` high with `mem_we` low and `mem_addr`
at the source address until `mem_gnt`. It then waits for `mem_rvalid` and stores `mem_rdata`. Next it holds `mem_req` and
`mem_we` high with the destination address and the stored byte until `mem_gnt`. Both addresses then advance by one (with
wrap-around at 255) and `remaining` falls by one.

## Memory outputs
`mem_req` is low while waiting for read data. `mem_addr` and `mem_wdata` are zero whenever they are not in use; `mem_wdata`
is only driven during a write.

## Finishing
After the write of the last byte the controller becomes idle and pulses `done` for one cycle. `busy` is high in every
state other than idle.

## Cancel
`cancel` during a transfer stops it after the write of the current byte, so memory never holds half a byte copy. The request
is remembered if it arrives earlier in the byte. A cancelled transfer also pulses `done`, and `remaining` shows how many
bytes were not copied. `cancel` while idle has no effect, also not on the next transfer.

## Reset
Synchronous, active low. The controller becomes idle and all registers go to zero.
