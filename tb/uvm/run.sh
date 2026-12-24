#!/usr/bin/env bash
# Builds the UVM testbench with Verilator and runs it on an RTL file.
#   tb/uvm/run.sh [rtl.sv] [log]
# Exit code 0 means that the scoreboard saw no mismatch and all coverage goals were reached.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
rtl=${1:-$here/../../designs/bench/sync_fifo/rtl.sv}
log=${2:-/dev/stdout}
uvm=${UVM_HOME:?set UVM_HOME to the Accellera uvm-core directory}
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT

verilator --binary --timing --top-module top -Mdir "$build" -o sim -j "$(nproc)" --CFLAGS "-O0" \
  -Wno-fatal -Wno-lint -Wno-style +define+UVM_NO_DPI "+incdir+$uvm/src" \
  "$uvm/src/uvm_pkg.sv" "$here/fifo_pkg.sv" "$here/top.sv" "$rtl" > "$build/build.log" 2>&1 ||
  { grep -E '%Error|error:' "$build/build.log" | head -20; exit 2; }

VERILATOR_SOLVER="${VERILATOR_SOLVER:-z3 --in}" "$build/sim" +UVM_NO_RELNOTES > "$build/run.log" 2>&1 || true
cat "$build/run.log" > "$log"
grep -q '^RESULT pass' "$build/run.log"
