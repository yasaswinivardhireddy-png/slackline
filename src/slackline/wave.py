"""Waveform access: a small VCD reader and tables that people and models can read."""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field

CYCLE_PS = 10_000
SAMPLE_PS = 4_000  # Just before the rising edge at 5 ns.


@dataclass
class Wave:
    """Value changes by signal name. Names are relative to the testbench, for example dut.count."""

    changes: dict[str, tuple[list[int], list[str]]] = field(default_factory=dict)
    widths: dict[str, int] = field(default_factory=dict)

    def at(self, name: str, cycle: int) -> str | None:
        """Binary value of a signal in a cycle, sampled just before the rising clock edge."""
        found = self.changes.get(name)
        if not found:
            return None
        times, values = found
        i = bisect.bisect_right(times, cycle * CYCLE_PS + SAMPLE_PS) - 1
        return values[i].rjust(self.widths[name], "0") if i >= 0 else None

    def resolve(self, signal: str) -> str | None:
        """Prefers the signal inside the design over the testbench copy with the same name."""
        return next((n for n in (f"dut.{signal}", signal) if n in self.changes), None)


def parse_vcd(text: str) -> Wave:
    wave = Wave()
    scope: list[str] = []
    ids: dict[str, list[str]] = {}
    header, _, body = text.partition("$enddefinitions")
    unit = 1
    found = re.search(r"\$timescale\s+(\d+)\s*(\w+)", header)
    if found:
        unit = int(found.group(1)) * {"ps": 1, "ns": 1000, "us": 1_000_000}.get(found.group(2), 1)
    for m in re.finditer(r"\$(scope|upscope|var)\b(.*?)\$end", header, re.S):
        words = m.group(2).split()
        if m.group(1) == "scope":
            scope.append(words[1])
        elif m.group(1) == "upscope":
            scope.pop()
        else:
            name = ".".join([*scope[1:], words[3]])
            ids.setdefault(words[2], []).append(name)
            wave.changes[name] = ([], [])
            wave.widths[name] = int(words[1])
    now = 0
    for line in body.splitlines()[1:]:
        if not line:
            continue
        kind = line[0]
        if kind == "#":
            now = int(line[1:]) * unit
            continue
        if kind in "bB":
            value, _, code = line[1:].partition(" ")
        elif kind in "01xXzZ":
            value, code = kind.lower(), line[1:]
        else:
            continue
        for name in ids.get(code.strip(), ()):
            times, values = wave.changes[name]
            if value[0] in "xz" and len(value) == 1:
                value = value * wave.widths[name]
            if times and times[-1] == now:
                values[-1] = value
            else:
                times.append(now)
                values.append(value)
    return wave


def show(value: str | None) -> str:
    """Decimal for short values and hexadecimal for wide ones, as an engineer would set the radix."""
    if value is None:
        return "-"
    if "x" in value or "z" in value:
        return "x"
    number = int(value, 2)
    return str(number) if len(value) <= 6 else f"0x{number:0{(len(value) + 3) // 4}x}"


def table(wave: Wave, signals: list[str], first: int, last: int, mark: int | None = None) -> str:
    """Text waveform with one row for each signal and one column for each cycle."""
    cycles = list(range(max(0, first), last + 1))
    rows = [["cycle", *(f"{c}{'*' if c == mark else ''}" for c in cycles)]]
    for signal in signals:
        name = wave.resolve(signal)
        if name:
            rows.append([signal, *(show(wave.at(name, c)) for c in cycles)])
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join(
        "  ".join(cell.ljust(w) if i == 0 else cell.rjust(w) for i, (cell, w) in enumerate(zip(r, widths, strict=True)))
        for r in rows
    )
