"""The chip design flow as a graph of cached steps, and the analysis of where its time goes."""

from __future__ import annotations

import json
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import formal, ppa, sim, tools
from .rtl import Design
from .sched import Job, StepFunction
from .store import Row, Store

Blob = Any
STEP_VERSION = "4"  # Raised when a step changes its meaning, which makes old results invalid.

TOOLS = {
    "lint": ["verilator"],
    "sim": ["iverilog"],
    "formal": ["sby", "yosys"],
    "ppa": ["yosys", "sta"],
}


def versions(step: str) -> str:
    found = [f"{t}={tools.version(t)}" for t in TOOLS.get(step, []) if tools.available(t)]
    if step == "ppa":
        found.append(f"liberty={ppa.liberty().name}:{ppa.liberty().stat().st_size}")
    return ";".join([STEP_VERSION, *found])


def lint(payload: dict[str, Any], blob: Blob) -> tuple[bool, dict[str, Any]]:
    with tempfile.TemporaryDirectory(prefix="slk_", ignore_cleanup_errors=True) as tmp:
        (Path(tmp) / "rtl.sv").write_text(blob(payload["rtl"]), encoding="utf-8", newline="\n")
        waived = ["-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL"]
        result = tools.run(["verilator", "--lint-only", "-Wall", *waived, "--top-module", payload["design"], "rtl.sv"], Path(tmp))
    findings = [line for line in result.output.splitlines() if line.startswith("%") and "Exiting" not in line]
    return not findings, {"findings": findings[:20]}


def simulate(payload: dict[str, Any], blob: Blob) -> tuple[bool, dict[str, Any]]:
    design = Design(payload["design"], blob(payload["rtl"]))
    result = sim.simulate(design, blob(payload["reference"]), payload["cycles"], payload["seed"], wave=False)
    return result.passed, {"status": result.status, "cycles": result.cycles, "log": "\n".join(result.log.splitlines()[:8])}


def prove(payload: dict[str, Any], blob: Blob) -> tuple[bool, dict[str, Any]]:
    design = Design(payload["design"], blob(payload["rtl"]), props=blob(payload["props"]))
    proof = formal.check_properties(design)
    if proof is None:
        return True, {"status": "no properties"}
    return proof.holds, {"status": proof.status, "detail": proof.detail}


def measure(payload: dict[str, Any], blob: Blob) -> tuple[bool, dict[str, Any]]:
    try:
        result = ppa.measure(Design(payload["design"], blob(payload["rtl"])))
    except ppa.SynthesisError as error:
        return False, {"error": str(error)}
    return True, result.as_dict()


STEPS: dict[str, StepFunction] = {"lint": lint, "sim": simulate, "formal": prove, "ppa": measure}


def regression(store: Store, designs: list[Design], seeds: int, cycles: int = 2000, reference: dict[str, str] | None = None) -> list[Job]:
    """Lint first, then all simulation seeds in parallel, then the proof and the PPA measurement of what survived."""
    jobs: list[Job] = []
    for design in designs:
        name, rtl_sha = design.name, store.put_blob(design.rtl)
        golden = store.put_blob((reference or {}).get(name, design.rtl))
        jobs.append(Job(f"{name}/lint", "lint", name, {"design": name, "rtl": rtl_sha}, priority=3))
        runs = []
        for seed in range(1, seeds + 1):
            payload = {"design": name, "rtl": rtl_sha, "reference": golden, "seed": seed, "cycles": cycles}
            runs.append(f"{name}/sim-{seed}")
            jobs.append(Job(runs[-1], "sim", name, payload, [f"{name}/lint"], priority=2))
        if design.props:
            payload = {"design": name, "rtl": rtl_sha, "props": store.put_blob(design.props)}
            jobs.append(Job(f"{name}/formal", "formal", name, payload, runs, priority=1))
        jobs.append(Job(f"{name}/ppa", "ppa", name, {"design": name, "rtl": rtl_sha}, runs))
    return jobs


def summary(store: Store, run_id: str) -> dict[str, Any]:
    rows = store.rows("SELECT * FROM jobs WHERE run_id = ? ORDER BY created", (run_id,))
    states: dict[str, int] = defaultdict(int)
    for row in rows:
        states[row["state"]] += 1
    ends = [r["finished"] for r in rows if r["finished"]]
    return {
        "run": run_id, "jobs": len(rows), "states": dict(states), "cached": sum(r["cached"] for r in rows),
        "seconds": round(max(ends) - min(r["created"] for r in rows), 2) if ends else 0.0,
        "failures": [{"job": r["name"], "result": json.loads(r["result"] or "{}")} for r in rows if r["state"] == "failed"],
        "ppa": {r["design"]: json.loads(r["result"]) for r in rows if r["step"] == "ppa" and r["state"] == "done"},
    }  # fmt: skip


def bottlenecks(store: Store, run_id: str) -> dict[str, Any]:
    """Explains the wall-clock time of a run: work and waiting by step, and the chain of jobs that set the end."""
    rows = {r["id"]: r for r in store.rows("SELECT * FROM jobs WHERE run_id = ?", (run_id,)) if r["finished"] and r["started"]}
    if not rows:
        return {"steps": [], "critical_path": [], "seconds": 0.0, "advice": "The run has no finished jobs."}
    needs: dict[str, list[str]] = defaultdict(list)
    for r in store.rows("SELECT job_id, needs FROM job_needs WHERE job_id LIKE ?", (f"{run_id}/%",)):
        needs[r["job_id"]].append(r["needs"])
    steps: dict[str, dict[str, float]] = defaultdict(lambda: {"jobs": 0, "cached": 0, "work": 0.0, "wait": 0.0})
    for r in rows.values():
        s = steps[r["step"]]
        s["jobs"] += 1
        s["cached"] += r["cached"]
        s["work"] += r["finished"] - r["started"]
        s["wait"] += max(0.0, r["started"] - (r["ready"] or r["created"]))

    def end(row: Row) -> tuple[float, float]:
        return row["finished"], row["started"]  # Short jobs can finish in the same tick of the clock; the later start decides.

    chain: list[Row] = []
    current: Row | None = max(rows.values(), key=end)
    while current:  # The dependency that finished last is what the job was waiting for.
        chain.append(current)
        before = [rows[n] for n in needs[current["id"]] if n in rows]
        current = max(before, key=end) if before else None
    chain.reverse()
    start = min(r["created"] for r in rows.values())
    total = max(r["finished"] for r in rows.values()) - start
    busy = sum(r["finished"] - r["started"] for r in chain)
    waited = sum(max(0.0, r["started"] - (r["ready"] or r["created"])) for r in chain)
    longest = max(chain, key=lambda r: r["finished"] - r["started"])
    if waited > busy:
        advice = f"Jobs on the critical path waited {waited:.1f} s for a free worker and ran {busy:.1f} s. More workers will help."
    else:
        seconds = longest["finished"] - longest["started"]
        advice = f"The critical path is work, not waiting. Its longest job is {longest['name']} with {seconds:.1f} s."
    return {
        "seconds": round(total, 2),
        "steps": [{"step": k, **{m: round(v, 2) for m, v in s.items()}} for k, s in sorted(steps.items(), key=lambda kv: -kv[1]["work"])],
        "critical_path": [
            {"job": r["name"], "step": r["step"], "wait": round(max(0.0, r["started"] - (r["ready"] or r["created"])), 2),
             "work": round(r["finished"] - r["started"], 2)} for r in chain
        ],
        "advice": advice,
    }  # fmt: skip
