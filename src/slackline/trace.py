"""Driver tracing: which statements and signals can explain a wrong value.

The dependencies come from the elaborated netlist, so they are exact. The statements come from the source text, because
that is what has to be read and changed.
"""

from __future__ import annotations

import difflib
import re
from collections import deque
from dataclasses import dataclass
from typing import Any

from . import wave as wv
from .rtl import Design, elaborate
from .sim import SimResult

DECLARATION = re.compile(r"^\s*(input|output|inout|parameter|localparam|typedef|import|`|//|\);)")


@dataclass(frozen=True)
class Cone:
    """Signals that feed a target, nearest first, with the number of clock edges in between, and their statements."""

    target: str
    signals: tuple[tuple[str, int], ...]
    lines: tuple[int, ...]


def fan_in(design: Design, target: str, max_edges: int = 2) -> dict[str, int]:
    """Named signals in the fan-in of the target, with the smallest number of registers crossed on the way."""
    module = elaborate(design.rtl, design.name)["modules"][design.name]
    names: dict[int, str] = {}
    for name, net in module["netnames"].items():
        if not net["hide_name"]:
            for bit in net["bits"]:
                if isinstance(bit, int):
                    names.setdefault(bit, name)
    driver: dict[int, dict[str, Any]] = {}
    writes: dict[str, list[dict[str, Any]]] = {}
    for cell in module["cells"].values():
        if cell["type"].startswith("$memwr"):
            writes.setdefault(cell["parameters"]["MEMID"], []).append(cell)
        for port, bits in cell["connections"].items():
            if cell["port_directions"].get(port) == "output":
                for bit in bits:
                    if isinstance(bit, int):
                        driver[bit] = cell

    found: dict[str, int] = {target: 0}
    seen: set[int] = set()
    queue = deque((bit, 0) for bit in module["netnames"][target]["bits"] if isinstance(bit, int))
    while queue:
        bit, edges = queue.popleft()
        if bit in seen:
            continue
        seen.add(bit)
        if bit in names:
            found.setdefault(names[bit], edges)
        cell_ = driver.get(bit)
        if cell_ is None:
            continue
        sources = [cell_]
        if cell_["type"].startswith("$memrd"):
            memory = cell_["parameters"]["MEMID"]
            found.setdefault(memory.lstrip("\\"), edges)
            sources += writes.get(memory, [])
        for source in sources:
            clocked = "dff" in source["type"] or source["type"].startswith("$memwr")
            if edges + clocked > max_edges:
                continue
            for port, bits in source["connections"].items():
                if source["port_directions"].get(port) != "output" and port not in ("CLK", "RD_CLK", "WR_CLK"):
                    # Clocked cells go to the back of the queue, which keeps the order nearest first.
                    queue.extend((b, edges + clocked) for b in bits if isinstance(b, int))
    return dict(sorted(found.items(), key=lambda kv: kv[1]))


def assignments(source: list[str], signal: str) -> set[int]:
    """Lines (from 1) that assign a signal, together with the conditions around them."""
    pattern = re.compile(rf"(?<![\w.]){re.escape(signal)}\s*(\[[^=]*\]\s*)*(<=|=)(?!=)")
    keep: set[int] = set()
    for i, line in enumerate(source):
        code = line.split("//")[0]
        if DECLARATION.match(code):
            continue
        hit = next((m for m in pattern.finditer(code) if code[: m.start()].count("(") == code[: m.start()].count(")")), None)
        if not hit:
            continue
        keep.add(i + 1)
        if code.lstrip().startswith("assign"):
            continue
        indent = len(line) - len(line.lstrip())
        for j in range(i - 1, -1, -1):
            above = source[j]
            depth = len(above) - len(above.lstrip())
            if not above.strip() or depth >= indent:
                continue
            keep.add(j + 1)
            indent = depth
            if re.match(r"\s*(always|assign|initial|module)", above):
                break
    return keep


def constants(source: list[str]) -> dict[str, int]:
    """Names of localparams and enum values, with the line that defines them."""
    names: dict[str, int] = {}
    inside = False
    for i, line in enumerate(source, 1):
        code = line.split("//")[0]
        inside = inside or bool(re.match(r"\s*(localparam|typedef\s+enum)\b", code))
        if inside:
            names.update({name: i for name in re.findall(r"\b([A-Z][A-Z0-9_]*)\b(?=\s*[=,}])", code)})
            inside = ";" not in code
    return names


def cone(design: Design, target: str, max_edges: int = 2) -> Cone:
    source = design.rtl.splitlines()
    signals = fan_in(design, target, max_edges)
    lines: set[int] = set()
    for name in signals:
        lines |= assignments(source, name)
    known = constants(source)
    lines |= {known[word] for n in lines for word in re.findall(r"\b[A-Z][A-Z0-9_]*\b", source[n - 1]) if word in known}
    module_line = next((i + 1 for i, text in enumerate(source) if text.lstrip().startswith("module ")), 0)
    return Cone(target, tuple(signals.items()), tuple(sorted(lines - {module_line})))


def numbered(rtl: str, lines: tuple[int, ...] | None = None) -> str:
    source = rtl.splitlines()
    wanted = lines if lines is not None else tuple(range(1, len(source) + 1))
    out, previous = [], 0
    for n in wanted:
        if previous and n > previous + 1:
            out.append("   ...")
        out.append(f"{n:3d}  {source[n - 1]}")
        previous = n
    return "\n".join(out)


def report(design: Design, result: SimResult, window: int = 5, max_signals: int = 16) -> str:
    """Failure report: the first mismatch, the waveform around it and the logic that drives the wrong signal."""
    if result.status == "compile_error":
        return "The design does not compile:\n" + result.log[:1500]
    if result.status == "timeout" or not result.mismatches or result.wave is None:
        return "The simulation did not finish. A combinational loop is the usual cause.\n" + result.log[-600:]
    first = result.mismatches[0].cycle
    wrong = [m for m in result.mismatches if m.cycle == first]
    out = [f"First failure in cycle {first}:"]
    out += [f"  {m.signal}: expected 0x{m.expected}, got 0x{m.got}" for m in wrong]
    target = wrong[0].signal
    c = cone(design, target)
    expected = [f"{m.signal}_expected" for m in wrong]
    inside = [n for n, _ in c.signals if n not in (design.clock,) and n not in {m.signal for m in wrong}]
    order = [*(m.signal for m in wrong), *expected, *inside][:max_signals]
    out += [
        "",
        "Waveform, sampled just before each rising clock edge (* marks the failure):",
        wv.table(result.wave, order, first - window, first, first),
        "",
        f"Statements that drive {target}, directly or through up to two registers:",
        numbered(design.rtl, c.lines),
    ]
    return "\n".join(out)


def unified_diff(before: str, after: str, name: str) -> str:
    return "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), f"a/{name}", f"b/{name}"))


def changed_lines(before: str, after: str) -> tuple[str, str]:
    """Removed and added lines of a patch, without context."""
    delta = [d for d in difflib.ndiff(before.splitlines(), after.splitlines()) if d[:2] in ("- ", "+ ")]
    return " ".join(d[2:].strip() for d in delta if d[0] == "-"), " ".join(d[2:].strip() for d in delta if d[0] == "+")
