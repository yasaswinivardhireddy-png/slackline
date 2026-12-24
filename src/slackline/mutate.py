"""Injects realistic single-statement bugs into correct RTL.

Every operator copies a mistake that people make: a wrong comparison, an off-by-one constant, a swapped branch, a wrong
signal, a missing condition, a lost inversion or a shifted slice.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .rtl import Design

SKIP = re.compile(
    r"^\s*(//|`|module\b|endmodule|input\b|output\b|inout\b|parameter\b|localparam\b|typedef\b|logic\b|reg\b|wire\b|integer\b|"
    r"int\b|\)|begin\b|end\b|endcase|default:\s*begin|always|$)"
)
KEYWORDS = {
    "if", "else", "case", "endcase", "begin", "end", "assign", "for", "int", "posedge", "negedge", "always_ff",
    "always_comb", "default", "signed", "unsigned", "logic",
}  # fmt: skip


@dataclass(frozen=True)
class Bug:
    kind: str
    line: int
    correct: str
    wrong: str
    rtl: str


Edit = tuple[str, str]  # (kind, new line)


def _replace(line: str, m: re.Match[str], text: str) -> str:
    return line[: m.start()] + text + line[m.end() :]


def _comparison(line: str) -> Iterator[Edit]:
    swap = {"==": "!=", "!=": "==", ">": ">=", ">=": ">", "<": "<="}
    for m in re.finditer(r"(?<=\s)(==|!=|>=|>|<)(?=\s)", line):
        yield "comparison", _replace(line, m, swap[m.group()])


def _operator(line: str) -> Iterator[Edit]:
    swap = {"+": "-", "-": "+", "&&": "||", "||": "&&", "&": "|", "|": "&", "^": "|", "<<": ">>", ">>": "<<", ">>>": ">>"}
    for m in re.finditer(r"(?<=[\w)\]}] )(\+|-|&&|\|\||&|\||\^|<<|>>>|>>)(?= )", line):
        yield "operator", _replace(line, m, swap[m.group()])


def _constant(line: str) -> Iterator[Edit]:
    for m in re.finditer(r"(\d+)'(d|b|h)([0-9a-fA-F]+)", line):
        width, base = int(m.group(1)), {"d": 10, "b": 2, "h": 16}[m.group(2)]
        value = int(m.group(3), base)
        for new in {(value + 1) % (1 << width), (value - 1) % (1 << width)} - {value}:
            digits = {"d": str(new), "b": f"{new:0{len(m.group(3))}b}", "h": f"{new:0{len(m.group(3))}X}"}[m.group(2)]
            yield "constant", _replace(line, m, f"{width}'{m.group(2)}{digits}")


def _inversion(line: str) -> Iterator[Edit]:
    for m in re.finditer(r"!(?=[\w(])", line):
        yield "inversion", _replace(line, m, "")
    for m in re.finditer(r"(?<=&& |\|\| )(?=[a-z]\w*(\[\w+\])?[\s);])", line):
        yield "inversion", _replace(line, m, "!")
    for m in re.finditer(r"\bif \((\w+(?:\[\w+\])?)\)", line):
        yield "inversion", _replace(line, m, f"if (!{m.group(1)})")


def _branches(line: str) -> Iterator[Edit]:
    m = re.search(r"\? ([^:?]+?) : ([^:?;]+?)(;|\))", line)
    if m and m.group(1) != m.group(2):
        yield "branches", _replace(line, m, f"? {m.group(2)} : {m.group(1)}{m.group(3)}")


def _slice(line: str) -> Iterator[Edit]:
    for m in re.finditer(r"\[(\d+):(\d+)\]", line):
        high, low = int(m.group(1)), int(m.group(2))
        if low > 0:
            yield "slice", _replace(line, m, f"[{high - 1}:{low - 1}]")
    for m in re.finditer(r"(?<=\w)\[(\d+)\]", line):
        yield "slice", _replace(line, m, f"[{int(m.group(1)) - 1 if int(m.group(1)) else 1}]")


def _missing_term(line: str) -> Iterator[Edit]:
    for m in re.finditer(r"([\w!\[\]]+|\([^()]*\)) (&&|\|\|) ([\w!\[\]]+|\([^()]*\))(?=[\s);])", line):
        yield "missing term", _replace(line, m, m.group(1))
        yield "missing term", _replace(line, m, m.group(3))


def _wrong_signal(line: str, widths: dict[str, int], rng: random.Random) -> Iterator[Edit]:
    target = re.match(r"\s*(?:assign\s+)?(\w+)[^=<]*(?:<=|=)", line)
    start = target.end() if target else 0
    for m in re.finditer(r"(?<!['.\w])[a-z_]\w*\b(?!\s*\()", line):
        name = m.group()
        if m.start() < start or name in KEYWORDS or name not in widths:
            continue
        others = [n for n, w in widths.items() if w == widths[name] and n not in (name, target and target.group(1), "clk")]
        if others:
            yield "wrong signal", _replace(line, m, rng.choice(others))


def candidates(design: Design, rng: random.Random) -> list[Bug]:
    """Every single-line mutation of the design, in random order. They are not checked yet."""
    source = design.rtl.splitlines()
    widths = {p.name: p.width for p in design.ports}
    for m in re.finditer(r"^\s*(?:logic|reg)\s*(?:signed\s*)?(?:\[(\d+):0\])?\s*([\w, ]+);", design.rtl, re.M):
        widths.update({n.strip(): int(m.group(1) or 0) + 1 for n in m.group(2).split(",")})
    operators: list[Callable[[str], Iterator[Edit]]] = [
        _comparison, _operator, _constant, _inversion, _branches, _slice, _missing_term,
    ]  # fmt: skip
    bugs: list[Bug] = []
    seen: set[tuple[int, str]] = set()
    for i, line in enumerate(source):
        if SKIP.match(line):
            continue
        edits = [e for op in operators for e in op(line)] + list(_wrong_signal(line, widths, rng))
        for kind, wrong in edits:
            if wrong != line and (i, wrong) not in seen:
                seen.add((i, wrong))
                bugs.append(Bug(kind, i + 1, line, wrong, "\n".join([*source[:i], wrong, *source[i + 1 :]]) + "\n"))
    rng.shuffle(bugs)
    return bugs
