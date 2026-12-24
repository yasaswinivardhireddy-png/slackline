# credit_tx: credit-based link transmitter

## Flow control
The transmitter starts with 5 credits, one for each buffer in the receiver. `in_ready` is high whenever at least one
credit is left; it does not depend on `credit_return` in the same cycle. A flit is sent in a cycle where `in_valid` and
`in_ready` are both high.

## Credit counter
Sending a flit uses one credit and `credit_return` gives one back. When both happen in the same cycle the counter does
not change. The counter never goes above 5: a return without a send while all 5 credits are present is a protocol error,
which leaves the counter alone and sets the sticky bit `credit_error` until reset.

## Link outputs
All link outputs are registered. `link_valid` is high for exactly the cycle after each sent flit. `link_data` holds the
data of the last sent flit and `link_parity` is the even-parity bit over that data and its `in_last` bit (the XOR of all
nine bits). Both keep their value when nothing is sent.

## Packet tracking
`in_packet` is set after a flit that is not the last of its packet and cleared after one with `in_last` high.

## Reset
Synchronous, active low. The counter goes to 5 and every other register to zero.
