"""Designs, their ports and their elaborated netlists."""

from __future__ import annotations

import functools
import json
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import tools

MODULE = re.compile(r"^\s*module\s+(\w+)", re.M)


@dataclass(frozen=True)
class Port:
    name: str
    direction: str
    width: int


@dataclass(frozen=True)
class Design:
    name: str
    rtl: str
    spec: str = ""
    props: str = ""
    path: Path | None = field(default=None, compare=False)

    @functools.cached_property
    def ports(self) -> tuple[Port, ...]:
        netlist = elaborate(self.rtl, self.name)
        return tuple(
            Port(name, p["direction"], len(p["bits"])) for name, p in netlist["modules"][self.name]["ports"].items()
        )

    @property
    def inputs(self) -> list[Port]:
        return [p for p in self.ports if p.direction == "input" and p.name not in (self.clock, self.reset)]

    @property
    def outputs(self) -> list[Port]:
        return [p for p in self.ports if p.direction == "output"]

    @property
    def clock(self) -> str | None:
        return next((p.name for p in self.ports if p.name in ("clk", "clock")), None)

    @property
    def reset(self) -> str | None:
        return next((p.name for p in self.ports if p.name in ("rst_n", "rst", "reset")), None)

    @property
    def reset_active_low(self) -> bool:
        return bool(self.reset and self.reset.endswith("_n"))

    def with_rtl(self, rtl: str) -> Design:
        return Design(self.name, rtl, self.spec, self.props, self.path)


class ElaborationError(ValueError):
    """The RTL does not elaborate; the message is the tool's own."""


@functools.lru_cache(maxsize=512)
def elaborate(rtl: str, top: str) -> dict[str, Any]:
    """Netlist of the design as Yosys JSON, after processes became registers and multiplexers."""
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        (work / "rtl.sv").write_text(rtl, encoding="utf-8", newline="\n")
        script = f"read_verilog -sv rtl.sv; hierarchy -check -top {top}; proc; write_json net.json"
        result = tools.run(["yosys", "-q", "-p", script], work, 60)
        if not result.ok:
            raise ElaborationError(result.output.strip()[-1500:])
        netlist: dict[str, Any] = json.loads((work / "net.json").read_text(encoding="utf-8"))
        return netlist


@functools.lru_cache(maxsize=512)
def structural_errors(rtl: str, top: str) -> str:
    """Conflicting drivers, combinational loops and undriven signals, or an empty text.

    They have to be excluded before any proof. Two different drivers of one signal are a contradiction, and from a
    contradiction everything follows: a solver would call such a circuit equivalent to any other. The check runs before
    any cleanup, because opt_clean hides a constant that is wired to the output of a gate.
    """
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        (work / "rtl.sv").write_text(rtl, encoding="utf-8", newline="\n")
        script = f"read_verilog -sv rtl.sv; hierarchy -check -top {top}; proc; flatten; check -assert"
        result = tools.run(["yosys", "-p", script], work, 60)
    if result.ok:
        return ""
    found = [line for line in result.output.splitlines() if line.startswith(("Warning:", "ERROR:"))]
    return "\n".join(dict.fromkeys(re.sub(r" \[\d+\]:?$", "", line) for line in found))[:600] or result.output[-400:]


def plain_verilog(rtl: str, top: str) -> str:
    """Translates SystemVerilog that the built-in parser of Yosys refuses, such as functions with control flow and arrays.

    The slang frontend reads the full language. Every tool accepts the simple Verilog that comes out.
    """
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        (work / "rtl.sv").write_text(rtl, encoding="utf-8", newline="\n")
        script = f"read_slang --top {top} rtl.sv; hierarchy -check -top {top}; proc; flatten; opt_clean; write_verilog -noattr plain.v"
        result = tools.run(["yosys", "-q", "-p", script], work, 60)
        if not result.ok:
            raise ElaborationError(result.output.strip()[-1500:])
        return (work / "plain.v").read_text(encoding="utf-8")


def rename_modules(rtl: str, suffix: str) -> str:
    """Gives every module in the text a new name, so that two versions can be simulated side by side."""
    names = MODULE.findall(rtl)
    return re.sub(r"\b(" + "|".join(map(re.escape, names)) + r")\b", lambda m: m.group(1) + suffix, rtl)


def load(directory: Path) -> Design:
    """Loads designs/<group>/<name>/ with rtl.sv and the optional spec.md and props.sv."""
    spec, props = directory / "spec.md", directory / "props.sv"
    return Design(
        directory.name,
        (directory / "rtl.sv").read_text(encoding="utf-8"),
        spec.read_text(encoding="utf-8") if spec.exists() else "",
        props.read_text(encoding="utf-8") if props.exists() else "",
        directory,
    )


def load_all(group: Path) -> list[Design]:
    return [load(d) for d in sorted(group.iterdir()) if (d / "rtl.sv").exists()]


def split_modules(path: Path) -> list[Design]:
    """Reads a file with many small modules as one design per module."""
    text = path.read_text(encoding="utf-8")
    found = re.findall(r"^module\s+(\w+).*?^endmodule", text, re.M | re.S)
    bodies = [m.group(0) + "\n" for m in re.finditer(r"^module\s+\w+.*?^endmodule", text, re.M | re.S)]
    return [Design(name, body) for name, body in zip(found, bodies, strict=True)]
