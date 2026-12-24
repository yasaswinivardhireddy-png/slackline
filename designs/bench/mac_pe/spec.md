# mac_pe: systolic-array processing element

## Weight register
The signed 8-bit weight is loaded from `w_in` on a clock edge with `load_w` high. An activation accepted on that same edge
is still multiplied by the old weight.

## Pipeline
The element has two stages. In stage 1, when `valid_in` is high, it registers the signed 16-bit product of `a_in` and the
weight together with `psum_in`. In stage 2 it adds the two and registers the result. `valid_out` is therefore `valid_in`
delayed by two cycles. Data registers keep their value when their stage is not valid.

## Activation forwarding
`a_out` is `a_in` registered once, when `valid_in` is high. It feeds the neighbouring element one cycle later.

## Saturation
The sum is computed with 19 bits so that it cannot wrap. Results above 131071 are clamped to 131071 and results below
-131072 are clamped to -131072. `saturated` is high together with a clamped result and low with one that was not clamped.
A sum equal to either limit is not a saturation.

## Reset
Synchronous, active low, clears every register including the weight.
