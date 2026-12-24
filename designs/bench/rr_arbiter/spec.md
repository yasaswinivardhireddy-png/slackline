# rr_arbiter: four-way round-robin arbiter

## Arbitration order
Each cycle the arbiter looks at `req` starting from the requester after the most recent winner and wrapping around, so
the most recent winner has the lowest priority. After reset the most recent winner is requester 3, which makes requester
0 the first in line.

## Grant outputs
All outputs are registered. When at least one request is pending, the next clock edge sets `gnt_valid`, sets `gnt` to the
one-hot grant of the chosen requester and sets `gnt_id` to its number. When no request is pending, `gnt_valid` and `gnt`
go to zero and `gnt_id` keeps its last value, so that the order is remembered.

## Lock
While `gnt_valid` and `lock` are high and the current winner still requests, the grant is held and no new arbitration
takes place. The hold ends as soon as `lock` falls or the winner drops its request.

## Reset
Synchronous, active low. `gnt` and `gnt_valid` are cleared and `gnt_id` is set to 3.
