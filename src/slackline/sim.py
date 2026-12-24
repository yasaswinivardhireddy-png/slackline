"""Constrained-random simulation of a design against its reference model, with Icarus Verilog.

The testbench is generated from the port list. It plays the part of a UVM driver and scoreboard: it drives biased random
stimulus into both models and compares every output just before each rising clock edge.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import tools
from .rtl import Design, Port, rename_modules
from .wave import Wave, parse_vcd

REF = "__ref"
MISMATCH = re.compile(r"^MISMATCH cycle=(\d+) signal=(\w+) expected=(\w+) got=(\w+)", re.M)
RESULT = re.compile(r"^RESULT (pass|fail) cycles=(\d+)", re.M)


@dataclass(frozen=True)
class Mismatch:
    cycle: int
    signal: str
    expected: str
    got: str


@dataclass
class SimResult:
    status: str  # pass, fail, compile_error, timeout
    log: str
    cycles: int = 0
    mismatches: list[Mismatch] = field(default_factory=list)
    wave: Wave | None = None
    seconds: float = 0.0

    @property
    def passed(self) -> bool:
        return self.status == "pass"


def _decl(kind: str, port: Port, suffix: str = "") -> str:
    width = f"[{port.width - 1}:0] " if port.width > 1 else ""
    return f"  {kind} {width}{port.name}{suffix};"


def _stimulus(port: Port) -> str:
    """Single bits get a bias that changes every 32 cycles; wider inputs mix random values with corner cases."""
    if port.width == 1:
        return f"      {port.name} = (($urandom(tb_seed) & 7) < tb_bias_{port.name});"
    words = (port.width + 31) // 32
    rnd = "{" + ", ".join(["$urandom(tb_seed)"] * words) + "}"
    ones = "{" + f"{port.width}" + "{1'b1}}"
    return (
        f"      case ($urandom(tb_seed) & 15)\n"
        f"        0: {port.name} = 0;\n"
        f"        1: {port.name} = {ones};\n"
        f"        2: {port.name} = 1 << ($urandom(tb_seed) % {port.width});\n"
        f"        3: {port.name} = {ones} >> 1;\n"
        f"        4: {port.name} = $urandom(tb_seed) & 3;\n"
        f"        5: {port.name} = {port.name};\n"
        f"        default: {port.name} = {rnd};\n"
        f"      endcase"
    )


def testbench(design: Design, cycles: int, seed: int, dump: bool = True) -> str:
    """Generated testbench. Inputs change on the falling edge and outputs are compared 4 ns later."""
    bits = [p for p in design.inputs if p.width == 1]
    lines = ["`timescale 1ns/1ps", "module tb;", "  integer tb_seed, tb_cycle, tb_first, tb_errors;"]
    if design.clock:
        lines.append(f"  reg {design.clock};")
    if design.reset:
        lines.append(f"  reg {design.reset};")
    lines += [_decl("reg", p) for p in design.inputs]
    lines += [f"  integer tb_bias_{p.name};" for p in bits]
    for p in design.outputs:
        lines += [_decl("wire", p), _decl("wire", p, "_expected")]
    shared = [p.name for p in design.ports if p.direction == "input"]
    dut = ", ".join(f".{n}({n})" for n in [*shared, *(p.name for p in design.outputs)])
    ref = ", ".join([f".{n}({n})" for n in shared] + [f".{p.name}({p.name}_expected)" for p in design.outputs])
    lines += [f"  {design.name} dut ({dut});", f"  {design.name}{REF} ref_model ({ref});"]

    active, idle = ("1'b0", "1'b1") if design.reset_active_low else ("1'b1", "1'b0")
    lines += ["  initial begin", f"    tb_seed = {seed}; tb_first = -1; tb_errors = 0;"]
    if design.clock:
        lines.append(f"    {design.clock} = 1'b0;")
    if design.reset:
        lines.append(f"    {design.reset} = {active};")
    lines += [f"    {p.name} = 0;" for p in design.inputs]
    if dump:
        # The internals of the reference model are never dumped, so they cannot leak into a debug session.
        lines += ['    $dumpfile("wave.vcd");', "    $dumpvars(1, tb);", "    $dumpvars(0, dut);"]
    lines.append(f"    for (tb_cycle = 0; tb_cycle < {cycles}; tb_cycle = tb_cycle + 1) begin")
    lines.append("      if (tb_cycle % 32 == 0) begin")
    lines += [f"        tb_bias_{p.name} = 1 + ($urandom(tb_seed) % 7);" for p in bits]
    lines.append("      end")
    if design.reset:
        lines.append(f"      {design.reset} = (tb_cycle < 2 || ($urandom(tb_seed) & 255) == 0) ? {active} : {idle};")
    lines += [_stimulus(p) for p in design.inputs]
    lines.append("      #4;")
    if design.clock:
        lines.append("      if (tb_cycle > 0) begin")
    else:
        lines.append("      begin")
    for p in design.outputs:
        lines += [
            f"        if ((^{p.name}_expected) !== 1'bx && {p.name} !== {p.name}_expected) begin",
            "          if (tb_first < 0) tb_first = tb_cycle;",
            "          tb_errors = tb_errors + 1;",
            f'          $display("MISMATCH cycle=%0d signal={p.name} expected=%h got=%h", '
            f"tb_cycle, {p.name}_expected, {p.name});",
            "        end",
        ]
    lines.append("      end")
    lines.append(f"      #1 {design.clock} = 1'b1; #5 {design.clock} = 1'b0;" if design.clock else "      #6;")
    lines += [
        "      if (tb_first >= 0 && tb_cycle >= tb_first + 3) tb_cycle = " + f"{cycles};",
        "    end",
        '    if (tb_errors == 0) $display("RESULT pass cycles=%0d", tb_cycle);',
        '    else $display("RESULT fail cycles=%0d", tb_first + 1);',
        "    $finish;",
        "  end",
        "endmodule",
    ]
    return "\n".join(lines) + "\n"


def simulate(
    design: Design, reference: str, cycles: int = 2000, seed: int = 1, wave: bool = True, timeout: float = 30.0
) -> SimResult:
    """Simulates design.rtl against the reference RTL and returns the first mismatches and the waveform."""
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        ports_from = design.with_rtl(reference)  # The reference defines the interface.
        for name, text in (
            ("tb.sv", testbench(ports_from, cycles, seed, wave)),
            ("dut.sv", design.rtl),
            ("ref.sv", rename_modules(reference, REF)),
        ):
            (work / name).write_text(text, encoding="utf-8", newline="\n")
        build = tools.run(["iverilog", "-g2012", "-s", "tb", "-o", "sim.vvp", "tb.sv", "dut.sv", "ref.sv"], work, 60)
        if not build.ok:
            return SimResult("compile_error", build.output.strip(), seconds=build.seconds)
        sim = tools.run(["vvp", "-n", "sim.vvp"], work, timeout)
        seconds = build.seconds + sim.seconds
        found = RESULT.search(sim.output)
        if sim.timed_out or not found:
            # A combinational loop never finishes, and a crash prints no result.
            return SimResult("timeout", sim.output[-2000:], seconds=seconds)
        mismatches = [Mismatch(int(c), s, e, g) for c, s, e, g in MISMATCH.findall(sim.output)]
        vcd = work / "wave.vcd"
        parsed = parse_vcd(vcd.read_text(encoding="utf-8", errors="replace")) if wave and vcd.exists() else None
        return SimResult(found.group(1), sim.output.strip(), int(found.group(2)), mismatches, parsed, seconds)


def regress(design: Design, reference: str, seeds: range | list[int], cycles: int = 2000) -> SimResult:
    """Runs several seeds and stops at the first failure."""
    total, last = 0.0, SimResult("pass", "")
    for seed in seeds:
        last = simulate(design, reference, cycles, seed)
        total += last.seconds
        if not last.passed:
            break
    last.seconds = total
    return last
