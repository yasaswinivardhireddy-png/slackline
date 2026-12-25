"""Power, performance and area: synthesis with Yosys and ABC, timing and power with OpenSTA.

Two levels are available. The quick level needs only Yosys and takes its delay from ABC; it ranks ideas during a search. The
signoff level adds OpenSTA and a gate-level simulation, whose switching activity gives the power.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from . import tools
from .rtl import Design, rename_modules
from .sim import REF, testbench


@dataclass(frozen=True)
class Ppa:
    area_um2: float
    cells: int
    delay_ps: float
    power_uw: float | None = None
    fmax_mhz: float | None = None
    level: str = "quick"

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


class SynthesisError(ValueError):
    """The RTL cannot be synthesized."""


def liberty() -> Path:
    """Cell library. The default is ASAP7, an open predictive 7 nm library."""
    path = Path(os.environ.get("SLACKLINE_LIBERTY", "pdk/asap7_rvt_tt.lib"))
    if not path.exists():
        raise tools.ToolError(f"{path} not found; run tools/fetch_pdk.py or set SLACKLINE_LIBERTY")
    return path.resolve()


def measure(design: Design, target_ps: int = 0, signoff: bool | None = None, workdir: Path | None = None) -> Ppa:
    """Synthesizes a design and measures it. target_ps drives the timing optimization; 0 asks for the fastest circuit."""
    if signoff is None:
        signoff = tools.available("sta")
    if workdir:
        return _measure(design, target_ps, signoff, workdir)
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        return _measure(design, target_ps, signoff, Path(tmp))


def _measure(design: Design, target_ps: int, signoff: bool, work: Path) -> Ppa:
    lib = liberty().as_posix()
    (work / "rtl.sv").write_text(design.rtl, encoding="utf-8", newline="\n")
    # A buffer drives every input and every output drives a small load, so that long wires are not free.
    (work / "abc.constr").write_text("set_driving_cell BUFx2_ASAP7_75t_R\nset_load 1.5\n", encoding="utf-8", newline="\n")
    target = max(target_ps, 1)
    abc = (
        "strash; ifraig; scorr; dc2; dretime; strash; &get -n; &dch -f; &nf; &put; "
        f"buffer -c; upsize -D {target}; dnsize -D {target}; stime -p\n"
    )
    (work / "abc.script").write_text(abc, encoding="utf-8", newline="\n")
    script = "; ".join([
        "read_verilog -sv rtl.sv",
        f"synth -flatten -top {design.name}",
        f"dfflibmap -liberty {lib}",
        f"abc -liberty {lib} -constr abc.constr -D {target} -script abc.script",
        "setundef -zero", "splitnets", "opt_clean -purge",
        f"tee -q -o stat.json stat -json -liberty {lib}",
        "write_verilog -noattr -noexpr -nohex -nodec netlist.v",
    ])  # fmt: skip
    result = tools.run(["yosys", "-p", script], work, 180)
    if not result.ok:
        errors = [line for line in result.output.splitlines() if "ERROR:" in line]
        if result.timed_out or not errors or "ABC" in errors[-1]:  # A crash says nothing about the design.
            raise tools.ToolError(f"yosys ended with code {result.code}: {result.output.strip()[-900:]}")
        raise SynthesisError(result.output.strip()[-1200:])
    stat = json.loads((work / "stat.json").read_text(encoding="utf-8"))["design"]
    if not stat.get("num_cells") or "area" not in stat:
        raise SynthesisError("nothing is left after synthesis; the outputs are constant or undriven")
    delays = [float(d) for d in re.findall(r"Delay\s*=\s*([\d.]+)\s*ps", result.output)]
    delay = delays[-1] if delays else 0.0
    quick = Ppa(round(float(stat["area"]), 2), int(stat["num_cells"]), round(delay, 1))
    return _signoff(design, quick, work) if signoff else quick


def gate_level_activity(design: Design, work: Path, cycles: int = 1000) -> bool:
    """Simulates the netlist against the RTL. It proves the synthesis result and records its switching activity."""
    lib = liberty().as_posix()
    models = tools.run(["yosys", "-q", "-p", f"read_liberty -ignore_miss_func {lib}; write_verilog -noattr cells.v"], work, 120)
    if not models.ok:
        raise tools.ToolError(models.output[-600:])
    (work / "tb.sv").write_text(testbench(design, cycles, seed=5), encoding="utf-8", newline="\n")
    (work / "ref.sv").write_text(rename_modules(design.rtl, REF), encoding="utf-8", newline="\n")
    build = tools.run(["iverilog", "-g2012", "-s", "tb", "-o", "gate.vvp", "tb.sv", "netlist.v", "cells.v", "ref.sv"], work)
    if not build.ok:
        raise tools.ToolError(build.output[-600:])
    return "RESULT pass" in tools.run(["vvp", "-n", "gate.vvp"], work, 120).output


def _signoff(design: Design, quick: Ppa, work: Path) -> Ppa:
    if not gate_level_activity(design, work):
        raise SynthesisError("the netlist does not match the RTL in simulation")
    period = 10_000  # Picoseconds, the clock of the testbench.
    clock = design.clock or "vclk"
    lines = [
        f"read_liberty {liberty().as_posix()}",
        "read_verilog netlist.v",
        f"link_design {design.name}",
        "set_cmd_units -time ps -capacitance fF",  # The default units depend on the library.
        f"create_clock -name {clock} -period {period}" + (f" [get_ports {clock}]" if design.clock else ""),
        f"set_input_delay 0 -clock {clock} [all_inputs -no_clocks]",
        f"set_output_delay 0 -clock {clock} [all_outputs]",
        "set_driving_cell -lib_cell BUFx2_ASAP7_75t_R [all_inputs -no_clocks]",
        "set_load -pin_load 1.5 [all_outputs]",
        'puts "SLACK [worst_slack -max]"',
        "read_vcd -scope tb/dut wave.vcd",
        "report_power -digits 6",
        "exit",
    ]
    (work / "sta.tcl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    result = tools.run(["sta", "-no_splash", "-exit", "sta.tcl"], work, 120)
    slack = re.search(r"SLACK (-?[\d.]+(?:e-?\d+)?)", result.output)
    power = re.search(r"^Total\s+\S+\s+\S+\s+\S+\s+(\S+)", result.output, re.M)
    if not slack or not power:
        raise tools.ToolError("OpenSTA gave no result: " + result.output[-900:])
    delay = period - float(slack.group(1))
    fmax = round(1e6 / delay, 1) if delay > 0 else None
    return Ppa(quick.area_um2, quick.cells, round(delay, 1), round(float(power.group(1)) * 1e6, 3), fmax, "signoff")
