"""Formal verification with SymbiYosys: equivalence of two versions of a block, and proof of its assertions."""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import tools
from .rtl import Design, rename_modules, structural_errors

GOLD = "__gold"


@dataclass(frozen=True)
class Proof:
    """proven: holds for ever. bounded: holds for `depth` cycles, no proof beyond. refuted: there is a counterexample.
    invalid: the circuit contradicts itself, so nothing can be proven about it."""

    status: str  # proven, bounded, refuted, invalid, timeout, error
    seconds: float
    detail: str = ""
    depth: int = 0

    @property
    def holds(self) -> bool:
        return self.status in ("proven", "bounded")


def miter(design: Design) -> str:
    """Drives both versions with the same free inputs and asserts that their outputs never differ after a reset."""
    ports, inputs = [], [p for p in design.ports if p.direction == "input"]
    for p in inputs:
        ports.append(f"input logic {f'[{p.width - 1}:0] ' if p.width > 1 else ''}{p.name}")
    body, checks = [], []
    for p in design.outputs:
        width = f"[{p.width - 1}:0] " if p.width > 1 else ""
        body.append(f"  logic {width}{p.name}_a, {p.name}_b;")
        checks.append(f"assert ({p.name}_a == {p.name}_b);")
    for name, suffix in ((design.name + GOLD, "_a"), (design.name, "_b")):
        pins = [f".{p.name}({p.name})" for p in inputs] + [f".{p.name}({p.name}{suffix})" for p in design.outputs]
        body.append(f"  {name} u{suffix} ({', '.join(pins)});")
    return _wrap("miter", design, ports, body, checks)


def _wrap(name: str, design: Design, ports: list[str], body: list[str], checks: list[str]) -> str:
    if not design.clock:
        body.append("  always_comb begin " + " ".join(checks) + " end")
    else:
        body.append("  logic started = 1'b0;")
        body.append(f"  always @(posedge {design.clock}) started <= 1'b1;")
        if design.reset:
            active = "!" if design.reset_active_low else ""
            body.append(f"  always_comb if (!started) assume ({active}{design.reset});")
        body.append("  always_comb if (started) begin " + " ".join(checks) + " end")
    return f"module {name} (" + ", ".join(ports) + ");\n" + "\n".join(body) + "\nendmodule\n"


def property_top(design: Design) -> str:
    """Connects the assertion module <name>_props to every port of the design."""
    ports = [p for p in design.ports if p.direction == "input"]
    header = [f"input logic {f'[{p.width - 1}:0] ' if p.width > 1 else ''}{p.name}" for p in ports]
    body = [f"  logic {f'[{p.width - 1}:0] ' if p.width > 1 else ''}{p.name};" for p in design.outputs]
    pins = ", ".join(f".{p.name}({p.name})" for p in design.ports)
    body += [f"  {design.name} dut ({pins});", f"  {design.name}_props checks ({pins});"]
    return _wrap("property_top", design, header, body, [])


def _sby(sources: dict[str, str], top: str, mode: str, depth: int, engines: list[str], timeout: float) -> Proof:
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        for name, text in sources.items():
            (work / name).write_text(text, encoding="utf-8", newline="\n")
        config = [
            "[options]", f"mode {mode}", f"depth {depth}", f"timeout {int(timeout)}", "[engines]", *engines,
            "[script]", *(f"read_verilog -sv -formal {n}" for n in sources), f"prep -flatten -top {top}",
            "[files]", *sources,
        ]  # fmt: skip
        (work / "run.sby").write_text("\n".join(config) + "\n", encoding="utf-8", newline="\n")
        result = tools.run(["sby", "-f", "run.sby"], work, timeout + 30)
    done = re.search(r"DONE \((\w+)", result.output)
    status = {"PASS": "proven" if mode == "prove" else "bounded", "FAIL": "refuted"}.get(done.group(1) if done else "", "error")
    if status == "error" and ("TIMEOUT" in result.output or "UNKNOWN" in result.output or result.timed_out):
        return Proof("timeout", result.seconds, "", depth)
    failed = re.search(r"(?:Assert failed|failed assertion)[^\n]*?(\w+\.sv:[\d.\-]+)", result.output)
    detail = failed.group(1) if failed and status == "refuted" else ("" if status != "error" else result.output.strip()[-900:])
    return Proof(status, result.seconds, detail, depth)


def _induct(design: Design, golden: str, timeout: float) -> Proof:
    """Matches registers and wires by name and proves all pairs together by induction.

    This is what makes checking a small edit fast. It can only confirm: a pair that stays open is not a counterexample.
    """
    side = "proc; flatten; memory_map; async2sync; opt_clean; rename -top {name}; design -stash {name}"
    script = "; ".join([
        f"read_verilog -sv gold.sv; hierarchy -top {design.name}{GOLD}", side.format(name="gold"),
        f"read_verilog -sv gate.sv; hierarchy -top {design.name}", side.format(name="gate"),
        "design -copy-from gold -as gold gold", "design -copy-from gate -as gate gate",
        "equiv_make gold gate equiv", "hierarchy -top equiv", "opt_expr; opt_merge; opt_clean",
        "equiv_simple -seq 3", "equiv_induct -seq 4", "equiv_status -assert",
    ])  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        (work / "gold.sv").write_text(rename_modules(golden, GOLD), encoding="utf-8", newline="\n")
        (work / "gate.sv").write_text(design.rtl, encoding="utf-8", newline="\n")
        result = tools.run(["yosys", "-p", script], work, timeout)
    proven = result.ok and "Equivalence successfully proven" in result.output
    return Proof("proven" if proven else "open", result.seconds, "" if proven else result.output[-400:])


def _cec(design: Design, golden: str, timeout: float) -> Proof:
    """Combinational equivalence with ABC. SAT sweeping finds equal points inside both circuits, so even a completely
    different structure of an adder or a picker is proven quickly."""
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        spent = 0.0
        for name, text in (("gold", golden), ("gate", design.rtl)):
            (work / f"{name}.sv").write_text(text, encoding="utf-8", newline="\n")
            script = f"read_verilog -sv {name}.sv; synth -flatten -top {design.name}; setundef -zero; aigmap; write_aiger {name}.aig"
            result = tools.run(["yosys", "-q", "-p", script], work, 60)
            spent += result.seconds
            if not result.ok:
                return Proof("error", spent, result.output[-400:])
        result = tools.run(["yosys-abc", "-c", f"cec -T {int(timeout)} gold.aig gate.aig"], work, timeout + 15)
    spent += result.seconds
    if "Networks are equivalent" in result.output:
        return Proof("proven", spent)
    return Proof("refuted" if "NOT EQUIVALENT" in result.output else "timeout", spent, result.output.strip()[-200:])


def prove(sources: dict[str, str], top: str, clocked: bool, depth: int = 16, timeout: float = 40.0) -> Proof:
    """A portfolio of engines, strongest first. The last ones only search for a bounded depth."""
    plan = [("prove", "abc pdr"), ("prove", "smtbmc bitwuzla")]
    if clocked:
        plan = [("prove", "abc pdr"), ("bmc", "abc bmc3"), ("bmc", "smtbmc yices")]
    spent = 0.0
    for mode, engine in plan:
        proof = _sby(sources, top, mode, depth if clocked else 1, [engine], timeout)
        spent += proof.seconds
        if proof.status in ("proven", "bounded", "refuted"):
            break
    return Proof(proof.status, spent, proof.detail, proof.depth)

def equivalent(design: Design, golden: str, depth: int = 16, timeout: float = 40.0) -> Proof:
    """Checks that design.rtl behaves exactly like the golden RTL, for every input sequence after a reset."""
    if design.rtl.split() == golden.split():
        return Proof("proven", 0.0, "identical text")
    if problem := structural_errors(design.rtl, design.name):
        return Proof("invalid", 0.0, problem)
    reference = design.with_rtl(golden)
    if not reference.clock:
        checked = _cec(design, golden, timeout)
        if checked.status in ("proven", "refuted"):
            return checked
    matched = _induct(design, golden, timeout)
    if matched.status == "proven":
        return matched
    sources = {"gold.sv": rename_modules(golden, GOLD), "gate.sv": design.rtl, "miter.sv": miter(reference)}
    proof = prove(sources, "miter", bool(design.clock), depth, timeout)
    return Proof(proof.status, matched.seconds + proof.seconds, proof.detail, proof.depth)

def check_properties(design: Design, depth: int = 16, timeout: float = 40.0) -> Proof | None:
    """Proves the assertions of the design, or returns None when it has none."""
    if not design.props:
        return None
    if problem := structural_errors(design.rtl, design.name):
        return Proof("invalid", 0.0, problem)
    sources = {"rtl.sv": design.rtl, "props.sv": design.props, "top.sv": property_top(design)}
    return prove(sources, "property_top", bool(design.clock), depth, timeout)
