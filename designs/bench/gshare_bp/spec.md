# gshare_bp: gshare branch predictor

## Prediction
The table has 16 two-bit saturating counters. The prediction index is bits 5:2 of `pc` XORed with the 4-bit global history
register `ghr`. `pred_taken` is the upper bit of the selected counter. Both outputs are combinational.

## Counter update
On a clock edge with `upd_valid` high, the counter at `upd_index` moves one step: up when `upd_taken` is high, down when it
is low. Counters saturate at 3 and at 0.

## Global history
On the same edge the history shifts left by one and the new outcome `upd_taken` enters at bit 0. History changes only on
an update, never on a prediction.

## Statistics
`miss_count` counts updates that have `upd_mispredict` set. It saturates at 255.

## Reset
Synchronous, active low. All counters go to 1 (weakly not taken), the history and the statistics to zero.
