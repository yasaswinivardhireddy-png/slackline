# rv_alu: integer ALU

## Operations
`op` selects the result `y`: 0 add, 1 subtract (`a` minus `b`), 2 shift left logical, 3 set to 1 if `a` is less than `b`
(signed), 4 the same comparison unsigned, 5 XOR, 6 shift right logical, 7 shift right arithmetic, 8 OR, 9 AND, 10 load upper
immediate, 11 signed minimum, 12 signed maximum. The block is combinational.

## Shifts
The shift amount is the low five bits of `b`. The upper bits of `b` are ignored. An arithmetic right shift copies the sign
bit of `a`.

## Load upper immediate
The result is the low 20 bits of `b` in bits 31 to 12, with zeros below.

## Comparison outputs
`eq`, `lt` (signed) and `ltu` (unsigned) compare `a` with `b` for every value of `op`. Branches use them.

## Illegal operations
Codes 13 to 15 are illegal: `y` is zero and `illegal` is high. `illegal` is low for every other code.
