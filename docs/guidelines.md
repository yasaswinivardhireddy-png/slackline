# RTL coding guidelines

These rules are indexed for search. The debug agent and the MCP server quote them when a failure matches.

## Reset values
Every register that controls behaviour has a reset value. Data registers may stay without reset when a valid bit covers them.
A missing reset shows up as X in simulation right after reset, not later.

## Counters and wrap-around
Compare a counter with the last legal value, not with the number of values: a counter from 0 to N-1 ends at N-1. An error by
one appears after exactly one full period, so look at the first wrap in the waveform.

## Simultaneous events
Write down what happens when two events meet in one cycle, such as push and pop, or send and credit return. A counter that
changes on both sides has to stay the same. Two separate if statements that assign the same counter lose one of the events.

## Priority of conditions
In a chain of if and else the first true condition wins. Flush and reset come first. When a failure appears only while two
requests are active, check the order of the conditions before anything else.

## Signed arithmetic
An expression is unsigned as soon as one operand is unsigned, and a part select is always unsigned. Extend the sign by hand or
with $signed on every operand. Failures appear only with negative values and are often off by a power of two.

## Width extension
Add one bit before an addition whose result may not wrap. The carry is lost when the sum has the width of the operands.
Saturation has to look at the wide result, not at the truncated one.

## Handshakes
Valid must not wait for ready, and it stays high with stable data until the transfer. A response register accepts a new
response in the cycle in which the old one is taken, otherwise back-to-back transfers lose data or stall.

## State machines
Give every state an exit and handle unused encodings. A machine that hangs is usually waiting for an event that already
happened one cycle earlier. Compare the cycle of the event with the cycle of the state change.

## Pointers and arbitration
A round-robin scan starts behind the last winner. Keep the last winner when nobody requests, or the order is lost. Test
fairness with all requests active for many cycles.

## Pipelines
Data and its valid bit need the same number of registers. When a value is right but arrives one cycle early or late, count the
registers on both paths.
