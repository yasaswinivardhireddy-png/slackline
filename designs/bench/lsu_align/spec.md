# lsu_align: load/store alignment unit

## Access size
`size` is 0 for a byte, 1 for a half-word and 2 for a word. The value 3 is reserved and is reported as misaligned. The
block is purely combinational and little-endian.

## Misalignment
A half-word access is misaligned when `addr[0]` is 1 and a word access when `addr` is not 0. Byte accesses are never
misaligned. A misaligned access drives `wstrb`, `mem_wdata` and `load_data` to zero.

## Stores
`wstrb` has one bit for each byte lane that is written: the lane selected by `addr` for a byte, the lower or upper two
lanes (selected by `addr[1]`) for a half-word, all four for a word. `mem_wdata` repeats the byte four times or the
half-word twice, so that the data is valid in every possible lane.

## Loads
The memory word is shifted right by 8 times `addr`. The low byte or half-word is then sign-extended to 32 bits, or
zero-extended when `is_unsigned` is high. A word is returned unchanged.
