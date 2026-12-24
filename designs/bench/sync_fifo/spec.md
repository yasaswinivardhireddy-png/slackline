# sync_fifo: synchronous FIFO

## Storage and pointers
Eight entries of 8 bits, one clock, synchronous active-low reset `rst_n`. A push is accepted when `push` is high and the
FIFO is not full; `din` is written at the write pointer, which then advances by one and wraps after entry 7. A pop is
accepted when `pop` is high and the FIFO is not empty; the read pointer then advances by one and wraps. Pushes to a full
FIFO and pops from an empty FIFO change neither the pointers nor the count, even when the other operation is accepted in
the same cycle.

## Read data
`dout` shows the oldest entry combinationally (first-word fall-through). It is zero while the FIFO is empty.

## Count
`count` is the number of stored entries, from 0 to 8. It rises by one on a push alone, falls by one on a pop alone, and
does not change when both are accepted in the same cycle.

## Flags
`full` is high when `count` is 8 and `empty` is high when `count` is 0. `almost_full` is high when `count` is 6 or more.
`almost_empty` is high when `count` is 2 or less. All four are combinational functions of `count`.

## Overflow
`overflow` is a sticky error bit. It is set on the clock edge after a push is attempted while the FIFO is full, and only
reset clears it.
