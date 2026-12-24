# tlb4: four-entry translation lookaside buffer

## Lookup
The lookup is combinational. `hit` is high when `lookup` is high and a valid entry has a tag equal to `vpn`. `ppn` is the
translation of the matching entry, or zero when there is no hit. If several entries match, the highest-numbered one wins.

## Permission fault
`fault` is high when there is a hit, `is_write` is high and the matching entry is not writable.

## Fill
On a clock edge with `fill` high the entry chosen by the replacement policy is overwritten with `fill_vpn`, `fill_ppn` and
`fill_writable`, and becomes valid. Invalid entries are used first, lowest number first. When all four are valid the
pseudo-LRU victim is replaced.

## Replacement
The three-bit tree points at the older side. Bit 0 selects the pair: 0 means the victim is in entries 0 and 1, 1 means it
is in entries 2 and 3. Bit 1 selects the victim inside entries 0 and 1, bit 2 inside entries 2 and 3. Every access (a hit
or a fill) makes the tree point away from the entry that was used: bit 0 becomes 1 after an access to entries 0 or 1 and
0 after an access to entries 2 or 3, and the bit of the accessed pair points at the other entry of that pair.

## Flush and priority
`flush` clears all valid bits and the tree. It has priority over a fill, and a fill has priority over the replacement
update of a hit in the same cycle.

## Reset
Synchronous, active low. Everything goes to zero.
