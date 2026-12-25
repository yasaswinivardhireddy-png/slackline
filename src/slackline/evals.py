"""Model harness: fixed benchmarks for models and agents, with the design tools as the judge.

A task never depends on another one, so a benchmark can be split into shards that run on different machines.
"""

from __future__ import annotations

import json
import random
import re
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from . import formal, mutate, rtl, sim, tools, trace
from . import wave as wv
from .agent import DebugAgent
from .llm import ChatModel, ModelError
from .rtl import Design

Json = dict[str, Any]


# --- Debug benchmark: repair injected bugs ----------------------------------------------------------------------------


def make_bugs(designs: list[Design], per_design: int, seed: int = 7) -> list[Json]:
    """Picks injected bugs that the simulation detects, spread over kinds and lines."""
    tasks: list[Json] = []
    for design in designs:
        rng = random.Random(f"{seed}/{design.name}")
        kinds: Counter[str] = Counter()
        used_lines: set[int] = set()
        picked = 0
        for limit in (1, 2, 99):
            for bug in mutate.candidates(design, rng):
                if picked == per_design:
                    break
                if kinds[bug.kind] >= limit or bug.line in used_lines:
                    continue
                result = sim.simulate(design.with_rtl(bug.rtl), design.rtl, wave=False)
                if result.status != "fail":
                    continue  # Not a bug, not detected, or it does not compile.
                picked += 1
                kinds[bug.kind] += 1
                used_lines.add(bug.line)
                tasks.append(
                    {"id": f"{design.name}-m{picked}", "design": design.name, "kind": bug.kind, "line": bug.line,
                     "correct": bug.correct, "wrong": bug.wrong}
                )  # fmt: skip
    return tasks


def broken_rtl(design: Design, task: Json) -> str:
    if "edits" in task:
        text = design.rtl
        for find, replace in task["edits"]:
            if text.count(find) != 1:
                raise ValueError(f"{task['id']}: the text to replace is not unique")
            text = text.replace(find, replace)
        return text
    source = design.rtl.splitlines()
    if source[task["line"] - 1] != task["correct"]:
        raise ValueError(f"{task['id']}: the design has changed")
    source[task["line"] - 1] = task["wrong"]
    return "\n".join(source) + "\n"


def load_bugs(bench: Path) -> list[Json]:
    tasks: list[Json] = json.loads((bench / "injected.json").read_text(encoding="utf-8"))
    hand = json.loads((bench / "handwritten.json").read_text(encoding="utf-8"))
    return tasks + [{**task, "kind": "handwritten"} for task in hand]


def judge(design: Design, patched: str) -> tuple[bool, str]:
    """Independent check of an accepted patch, with new seeds and a formal comparison with the original design."""
    candidate = design.with_rtl(patched)
    fresh = sim.regress(candidate, design.rtl, range(101, 109), cycles=4000)
    if not fresh.passed:
        return False, "wrong: fails with new seeds"
    proof = formal.equivalent(candidate, design.rtl)
    return proof.status not in ("refuted", "invalid"), f"equivalence {proof.status}"


MODES: dict[str, Json] = {
    "log": {"max_turns": 1, "max_patches": 1, "use_trace": False},  # One answer from the simulator log.
    "trace": {"max_turns": 1, "max_patches": 1, "use_trace": True},  # One answer with waveform and driver trace.
    # The full loop. The first attempt has the same effort as the other modes.
    "agent": {"max_turns": 10, "max_patches": 4, "use_trace": True, "efforts": ("low", "medium", "medium", "high")},
}


def debug_task(model: ChatModel, design: Design, task: Json, mode: str, options: Json) -> Json:
    started = time.perf_counter()
    agent = DebugAgent(model, options=options, **MODES[mode])
    outcome = agent.run(design.with_rtl(broken_rtl(design, task)), design.rtl)
    correct, note = judge(design, outcome.rtl) if outcome.fixed else (False, outcome.reason)
    prompt, completion = outcome.tokens
    return {
        "suite": "debug", "id": task["id"], "design": design.name, "kind": task["kind"], "mode": mode, "model": model.name,
        "accepted": outcome.fixed, "correct": correct, "note": note, "patches": outcome.patches, "turns": len(outcome.steps),
        "prompt_tokens": prompt, "completion_tokens": completion, "seconds": round(time.perf_counter() - started, 1),
        "root_cause": outcome.root_cause, "actions": [s.action for s in outcome.steps],
        "patch": trace.unified_diff(broken_rtl(design, task), outcome.rtl, "rtl.sv") if outcome.fixed else "",
    }  # fmt: skip


# --- VerilogEval: write a module from its specification ----------------------------------------------------------------

WRITER = """You write synthesizable SystemVerilog for a chip design team. Implement the module exactly as specified.
Answer with the complete module in one ```verilog block and nothing else."""
MISMATCHES = re.compile(r"Mismatches: (\d+) in (\d+) samples")
FIRST = re.compile(r"First mismatch occurred at time (\d+)")


def module_from(text: str) -> str:
    blocks = re.findall(r"```(?:\w+)?\s*\n(.*?)```", text, re.S)
    code = next((b for b in reversed(blocks) if "module" in b), text)
    found = re.search(r"((?:^\s*`[^\n]*\n)*^\s*module\b.*endmodule)", code, re.S | re.M)
    return (found.group(1) if found else code).strip() + "\n"


def verilog_check(code: str, test: Path, reference: Path) -> tuple[bool, str]:
    """Runs the benchmark's own testbench. The feedback has the waveform around the first mismatch."""
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        (work / "top.sv").write_text(code, encoding="utf-8", newline="\n")
        for source in (test, reference):
            (work / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        build = tools.run(
            # The testbenches of the benchmark use a signal before its declaration, which new versions of Icarus refuse.
            ["iverilog", "-g2012", "-gno-strict-declaration", "-Wall", "-Winfloop", "-Wno-timescale", "-s", "tb", "-o", "s.vvp",
             "top.sv", test.name, reference.name], work, 60
        )  # fmt: skip
        if not build.ok:
            errors = [line for line in build.output.splitlines() if "error" in line or "syntax" in line]
            return False, "It does not compile:\n" + "\n".join(errors[:12] or build.output.splitlines()[:12])
        run = tools.run(["vvp", "-n", "s.vvp"], work, 60)
        found = MISMATCHES.search(run.output)
        if run.timed_out or not found or "TIMEOUT" in run.output:
            return False, "The simulation does not finish. Look for a combinational loop."
        if found.group(1) == "0":
            return True, ""
        hints = [line for line in run.output.splitlines() if line.startswith("Hint: Output") and "no mismatches" not in line]
        first = FIRST.search(run.output)
        table = ""
        vcd = work / "wave.vcd"
        if first and vcd.exists():
            wave = wv.parse_vcd(vcd.read_text(encoding="utf-8", errors="replace"))
            table = _event_table(wave, int(first.group(1)))
        return False, f"It fails {found.group(1)} of {found.group(2)} samples.\n" + "\n".join(hints[:6]) + table


def _event_table(wave: wv.Wave, time_ps: int, rows: int = 10) -> str:
    """Values at the half clock periods before the first mismatch (these testbenches use a 10 ps clock)."""
    skip = ("wavedrom", "tb_m", "strobe", "stats")
    names = [n for n in wave.changes if n.count(".") == 0 and not n.startswith(skip)]
    times = [t for t in range(time_ps - 5 * (rows - 1), time_ps + 1, 5) if t >= 0]
    lines = []
    for name in names[:14]:
        changes, values = wave.changes[name]
        cells = []
        for t in times:
            before = [v for c, v in zip(changes, values, strict=True) if c < t or (c == t and t == times[-1])]
            cells.append(wv.show(before[-1].rjust(wave.widths[name], "0")) if before else "-")
        lines.append(f"{name:16s} " + " ".join(c.rjust(6) for c in cells))
    head = f"{'time (ps)':16s} " + " ".join(str(t).rjust(6) for t in times)
    return "\n\nWaveform up to the first mismatch (_ref is correct, _dut is yours):\n" + "\n".join([head, *lines])


def verilog_task(model: ChatModel, dataset: Path, name: str, rounds: int, options: Json) -> Json:
    """Lets the model write a module, and repair it with the feedback of the testbench.

    The reference solution runs first. When it does not pass its own testbench, no answer can, and a broken installation
    shows itself before any model time is spent.
    """
    started = time.perf_counter()
    test, reference = dataset / f"{name}_test.sv", dataset / f"{name}_ref.sv"
    solvable, feedback = verilog_check(reference.read_text(encoding="utf-8").replace("RefModule", "TopModule"), test, reference)
    prompt = (dataset / f"{name}_prompt.txt").read_text(encoding="utf-8")
    messages: list[Json] = [{"role": "system", "content": WRITER}, {"role": "user", "content": prompt.strip()}]
    tokens = [0, 0]
    passed_at = 0
    for attempt in range(1, rounds + 1 if solvable else 1):
        try:
            reply = model.chat(messages, **options)
        except ModelError as error:
            feedback = f"model error: {error}"
            break
        tokens[0] += reply.prompt_tokens
        tokens[1] += reply.completion_tokens
        code = module_from(reply.text)
        ok, feedback = verilog_check(code, test, reference)
        if ok:
            passed_at = attempt
            break
        # Only the latest attempt is kept, which bounds the context.
        messages = [
            *messages[:2],
            {"role": "assistant", "content": f"```verilog\n{code}```"},
            {"role": "user", "content": f"{feedback}\n\nFind the cause and answer with the complete corrected module."},
        ]
    return {
        "suite": "verilog-eval", "id": name, "model": model.name, "passed_at": passed_at, "rounds": rounds, "solvable": solvable,
        "prompt_tokens": tokens[0], "completion_tokens": tokens[1], "seconds": round(time.perf_counter() - started, 1),
        "note": "" if passed_at else feedback[:300],
    }  # fmt: skip


# --- Reports ----------------------------------------------------------------------------------------------------------


def shard(tasks: list[Any], spec: str) -> list[Any]:
    """'2/8' is the second of eight interleaved shards."""
    index, count = (int(x) for x in spec.split("/"))
    return tasks[index - 1 :: count]


def summarize(rows: Iterable[Json]) -> Json:
    out: Json = {}
    groups: dict[tuple[str, str, str], list[Json]] = defaultdict(list)
    for row in rows:
        groups[(row["suite"], row["model"], row.get("mode", "agent"))].append(row)
    for (suite, model, mode), items in sorted(groups.items()):
        n = len(items)
        entry: Json = {
            "tasks": n,
            "completion_tokens_per_task": round(sum(r["completion_tokens"] for r in items) / n),
            "seconds_per_task": round(sum(r["seconds"] for r in items) / n, 1),
        }
        if suite == "debug":
            accepted = [r for r in items if r["accepted"]]
            entry |= {
                "fixed": sum(r["correct"] for r in items),
                "fix_rate": round(100 * sum(r["correct"] for r in items) / n, 1),
                "accepted": len(accepted),
                "accepted_but_wrong": sum(not r["correct"] for r in accepted),
                "proven_equivalent": sum(r["note"] == "equivalence proven" for r in accepted),
                "fixed_by_first_patch": sum(r["correct"] and r["patches"] == 1 for r in items),
                "by_kind": {
                    k: f"{sum(r['correct'] for r in items if r['kind'] == k)}/{sum(r['kind'] == k for r in items)}"
                    for k in sorted({r["kind"] for r in items})
                },
            }
        elif suite == "ppa":
            verdicts = Counter(i["status"] for r in items for i in r["ideas"])
            entry |= {
                "ideas": dict(verdicts),
                "results": {r["design"]: f"area {r['area_change']:+.1f}%, delay {r['delay_change']:+.1f}%" for r in items},
            }
        else:
            rounds = max(r["rounds"] for r in items)
            entry["reference_fails_its_own_testbench"] = sum(not r["solvable"] for r in items)
            entry["pass_rate_by_round"] = [
                round(100 * sum(0 < r["passed_at"] <= k for r in items) / n, 1) for k in range(1, rounds + 1)
            ]
        out.setdefault(suite, {}).setdefault(model, {})[mode] = entry
    return out


def failure_report(design: Design, task: Json) -> str:
    """What an engineer sees first for a benchmark task."""
    broken = design.with_rtl(broken_rtl(design, task))
    return trace.report(broken, sim.simulate(broken, design.rtl))


def bench_designs(root: Path) -> dict[str, Design]:
    return {d.name: d for d in rtl.load_all(root)}
