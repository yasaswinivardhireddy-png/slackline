# hazard_sb: register scoreboard

## Busy bits
`busy` has one bit for each of the eight registers. A bit is set when an instruction that writes the register is issued and
cleared when its result is written back. Register 0 is hardwired to zero and is never marked busy.

## Write-back bypass
A register that is written back in the current cycle already counts as free for the hazard checks of that cycle.

## Hazards and stall
An instruction must wait when its first source is busy, when it uses its second source and that is busy, or when it writes a
register that is busy (write after write). It must also wait when 4 writes are in flight, unless one of them is written back
in this cycle. `stall` is high when `issue_valid` is high and any of these conditions holds.

## Issue
`issue_fire` is high when a valid instruction is neither stalled nor flushed. Only a fired instruction changes the scoreboard.

## In-flight counter
`inflight` is the number of busy registers. It rises when a write is issued, falls when a busy register is written back, and
does not change when both happen. A write-back to a register that is not busy is ignored. `idle` is high when no register is
busy.

## Flush and reset
`flush` and the synchronous active-low reset clear all busy bits and the counter. `flush` has priority over issue and
write-back.
