# uart_tx: UART transmitter

## Frame format
A frame is one start bit (0), eight data bits with the least significant bit first, an even-parity bit when parity is
enabled, and one stop bit (1). The line `tx` is high while the transmitter is idle.

## Bit timing
Every bit lasts exactly 4 clock cycles. The bit timer restarts when a frame begins, so the start bit is also 4 cycles long.

## Starting a frame
A frame begins on a clock edge with `start` high while the transmitter is idle. `data` and `parity_en` are captured on that
edge and later changes do not affect the frame. `start` is ignored while `busy` is high.

## Parity
The parity bit is the XOR of the eight data bits. The bit is left out when `parity_en` was low at the start.

## Status
`busy` is high from the start bit through the end of the stop bit. `done` is high for one cycle, the first idle cycle after
the stop bit. A new frame may be started in that cycle.

## Reset
Synchronous, active low. The transmitter becomes idle.
