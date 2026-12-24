"""Builds post-training data for the bug-fixing model. The simulator is the only source of labels.

Every example is a bug that was injected into a training block, confirmed by a failing simulation, and explained by the same
driver trace that the debug agent uses. The label is the original line.

    python -m training.dataset --out data/sft.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from slackline import evals, mutate, rtl, sim, trace
from slackline.rtl import Design

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = (
    "One line of this SystemVerilog block is wrong. Answer with its line number and the corrected line and nothing else, "
    "for example: 12: assign ready = !full;"
)


def prompt(design: Design, result: sim.SimResult) -> str | None:
    """Short failure description: the wrong output and the statements that drive it."""
    if not result.mismatches:
        return None
    first = result.mismatches[0]
    wrong = [m for m in result.mismatches if m.cycle == first.cycle]
    cone = trace.cone(design, wrong[0].signal)
    header = next(i for i, line in enumerate(design.rtl.splitlines(), 1) if line.strip().startswith(");"))
    lines = tuple(n for n in cone.lines if n > header)
    values = "; ".join(f"{m.signal} is {m.got}, should be {m.expected}" for m in wrong[:3])
    return f"{design.name}, cycle {first.cycle}: {values}\n{trace.numbered(design.rtl, lines)}"


def answer(line: int, text: str) -> str:
    return f"{line}: {text.strip()}"


def parse_answer(design: Design, text: str) -> str | None:
    """Applies an answer such as '27: count <= count + 4'd1;' to the block."""
    number, _, code = text.strip().partition(":")
    source = design.rtl.splitlines()
    if not number.strip().isdigit() or not code.strip() or not 1 <= int(number) <= len(source):
        return None
    old = source[int(number) - 1]
    source[int(number) - 1] = old[: len(old) - len(old.lstrip())] + code.strip()
    return "\n".join(source) + "\n"


def example(design: Design, bug: mutate.Bug) -> dict[str, Any] | None:
    broken = design.with_rtl(bug.rtl)
    try:
        result = sim.simulate(broken, design.rtl, cycles=1500)
        text = prompt(broken, result) if result.status == "fail" else None
    except (rtl.ElaborationError, KeyError):
        return None
    if text is None or f"\n{bug.line:3d}  " not in text:
        return None  # Not detected, or the trace does not reach the bug.
    return {
        "design": design.name, "kind": bug.kind, "line": bug.line, "prompt": text, "answer": answer(bug.line, bug.correct),
        "wrong": bug.wrong,
    }  # fmt: skip


def build(designs: list[Design], seeds: int, workers: int) -> list[dict[str, Any]]:
    jobs = {}
    for design in designs:
        for seed in range(seeds):  # Another seed gives other choices for the "wrong signal" bugs.
            for bug in mutate.candidates(design, random.Random(f"{design.name}/{seed}")):
                jobs[(design.name, bug.line, bug.wrong)] = (design, bug)
    with ThreadPoolExecutor(workers) as pool:
        rows = [r for r in pool.map(lambda job: example(*job), jobs.values()) if r]
    random.Random(0).shuffle(rows)
    return rows


def benchmark(limit: int | None = None) -> list[dict[str, Any]]:
    """Held-out tasks: the injected single-line bugs of the benchmark designs, none of which is used for training."""
    bench = ROOT / "designs" / "bench"
    designs, rows = evals.bench_designs(bench), []
    for task in json.loads((bench / "injected.json").read_text(encoding="utf-8"))[:limit]:
        design = designs[task["design"]]
        broken = design.with_rtl(evals.broken_rtl(design, task))
        text = prompt(broken, sim.simulate(broken, design.rtl))
        rows.append({**task, "prompt": text, "answer": answer(task["line"], task["correct"])})
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("data/sft.jsonl"))
    parser.add_argument("--seeds", type=int, default=2)
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 4)
    args = parser.parse_args()
    blocks = rtl.split_modules(ROOT / "designs" / "train" / "blocks.sv")
    data = build(blocks, args.seeds, args.workers)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(r) + "\n" for r in data), encoding="utf-8", newline="\n")
    average = sum(len(r["prompt"]) for r in data) // len(data)
    print(f"{len(data)} verified examples from {len(blocks)} blocks, average prompt {average} characters")
