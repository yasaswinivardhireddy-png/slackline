"""Command line: slackline <command>."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from . import agent, evals, flow, formal, ideas, ppa, rtl, sim, trace
from .llm import OpenAIModel
from .sched import Scheduler, Worker
from .store import Store

ROOT = Path(os.environ.get("SLACKLINE_ROOT", Path(__file__).resolve().parents[2]))
BENCH = ROOT / "designs" / "bench"


def _design(path: str) -> rtl.Design:
    directory = Path(path) if Path(path).exists() else BENCH / path
    return rtl.load(directory)


def _model(args: argparse.Namespace) -> OpenAIModel:
    return OpenAIModel(args.url, args.model)


def _options(args: argparse.Namespace) -> dict[str, Any]:
    options: dict[str, Any] = json.loads(args.options)
    return options


def cmd_sim(args: argparse.Namespace) -> int:
    """Simulates an RTL file against the reference design and explains the first failure."""
    design = _design(args.design)
    candidate = design.with_rtl(Path(args.rtl).read_text(encoding="utf-8")) if args.rtl else design
    result = sim.regress(candidate, design.rtl, range(1, args.seeds + 1))
    print(f"PASS, {args.seeds} seeds" if result.passed else trace.report(candidate, result))
    return 0 if result.passed else 1


def cmd_equiv(args: argparse.Namespace) -> int:
    design = _design(args.design)
    proof = formal.equivalent(design.with_rtl(Path(args.rtl).read_text(encoding="utf-8")), design.rtl)
    print(f"{proof.status} in {proof.seconds:.1f} s {proof.detail}")
    return 0 if proof.holds else 1


def cmd_debug(args: argparse.Namespace) -> int:
    design = _design(args.design)
    broken = design.with_rtl(Path(args.rtl).read_text(encoding="utf-8"))

    def show(step: agent.Step) -> None:
        print(f"[{step.action}, {step.seconds:.0f} s] {step.result.splitlines()[0] if step.result else ''}", flush=True)

    outcome = agent.DebugAgent(_model(args), options=_options(args), on_step=show).run(broken, design.rtl)
    print(outcome.root_cause or outcome.reason)
    if outcome.fixed and args.out:
        Path(args.out).write_text(outcome.rtl, encoding="utf-8", newline="\n")
    return 0 if outcome.fixed else 1


def cmd_ppa(args: argparse.Namespace) -> int:
    """Measures power, performance and area, and compares them with golden values when a file is given."""
    chosen = [_design(d) for d in args.designs] or rtl.load_all(BENCH)
    measured = {d.name: ppa.measure(d, signoff=False if args.quick else None).as_dict() for d in chosen}
    if args.out:
        Path(args.out).write_text(json.dumps(measured, indent=1) + "\n", encoding="utf-8", newline="\n")
    if any(m["level"] == "signoff" and not 10 < m["delay_ps"] < 5000 for m in measured.values()):
        raise SystemExit("implausible delay for a small 7 nm block; check the units")
    worse = []
    # A project without accepted values passes; its first measurement becomes the golden file.
    golden = json.loads(Path(args.golden).read_text(encoding="utf-8")) if args.golden and Path(args.golden).exists() else {}
    for name, values in measured.items():
        line = f"{name:12s} " + "  ".join(f"{k} {v}" for k, v in values.items() if k != "level")
        for metric in ("area_um2", "delay_ps", "power_uw"):
            old, new = golden.get(name, {}).get(metric), values.get(metric)
            if old and new and new > old * (1 + args.tolerance / 100):
                worse.append(f"{name}: {metric} grew by {100 * (new - old) / old:.1f}%")
        print(line)
    print("\n".join(["PPA regression:", *worse]) if worse else "No PPA regression." if golden else "", end="\n" if golden else "")
    return 1 if worse else 0


def cmd_idea(args: argparse.Namespace) -> int:
    """Checks a rewrite of a block: is it equivalent, and does it improve the goal?"""
    path = Path(args.design)
    design = rtl.load(path if path.exists() else ROOT / "designs" / "ppa" / args.design)
    base = ppa.measure(design, signoff=False)
    idea = ideas.evaluate(design, Path(args.rtl).read_text(encoding="utf-8"), base, base, args.goal)
    print(idea.summary(base))
    return 0 if idea.status == "improved" else 1


def cmd_regress(args: argparse.Namespace) -> int:
    """Runs lint, simulation, proofs and PPA for all designs, using every core and the result cache."""
    store = Store(args.db)
    scheduler = Scheduler(store)
    chosen = [_design(d) for d in args.designs] or rtl.load_all(BENCH)
    run_id = scheduler.submit(args.name, flow.regression(store, chosen, args.seeds), flow.versions, args.revision)
    if args.workers:
        Worker(scheduler, flow.STEPS, args.workers).run(drain=True)
    else:  # Other machines do the work.
        while scheduler.pending(run_id):
            time.sleep(1)
    result = flow.summary(store, run_id)
    report = flow.bottlenecks(store, run_id)
    print(f"{result['jobs']} jobs in {result['seconds']} s, {result['cached']} cached, {result['states']}")
    print(report["advice"])
    for failure in result["failures"]:
        print(f"FAILED {failure['job']}: {json.dumps(failure['result'])[:300]}")
    if args.logs:
        Path(args.logs).mkdir(parents=True, exist_ok=True)
        for failure in result["failures"]:
            text = failure["result"].get("log") or json.dumps(failure["result"])
            (Path(args.logs) / (failure["job"].replace("/", ".") + ".log")).write_text(text + "\n", encoding="utf-8")
    if args.out:
        Path(args.out).write_text(json.dumps({**result, "bottlenecks": report}, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 1 if result["failures"] else 0


def cmd_worker(args: argparse.Namespace) -> int:
    """Works off the job queue until it is stopped."""
    worker = Worker(Scheduler(Store(args.db)), flow.STEPS, args.slots)
    print(f"worker {worker.name} with {args.slots} slots", flush=True)
    try:
        worker.run(drain=args.drain)
    except KeyboardInterrupt:
        worker.stop.set()
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    """Serves the REST API and the dashboard."""
    import uvicorn

    from .api import create_app

    uvicorn.run(create_app(ROOT, Store(args.db)), host=args.host, port=args.port, log_level="warning")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    """Serves the tools to an AI assistant over MCP (stdio)."""
    from .mcp_server import build

    build(ROOT).run()
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    """Runs one shard of a benchmark and appends one JSON line for each task."""
    model, options = _model(args), _options(args)
    jobs: list[tuple[str, Any]] = []
    if args.suite == "debug":
        designs = evals.bench_designs(BENCH)
        tasks = evals.shard(evals.load_bugs(BENCH), args.shard)[: args.limit]
        jobs = [(mode, task) for task in tasks for mode in args.modes.split(",")]
    elif args.suite == "ppa":
        blocks = {d.name: d for d in rtl.load_all(ROOT / "designs" / "ppa")}
        jobs = evals.shard([(goal, name) for name in blocks for goal in ("delay", "area")], args.shard)[: args.limit]
    else:
        dataset = Path(args.dataset)
        names = sorted(p.name.removesuffix("_prompt.txt") for p in dataset.glob("*_prompt.txt"))
        jobs = [("agent", name) for name in evals.shard(names, args.shard)[: args.limit]]
    with Path(args.out).open("a", encoding="utf-8", newline="\n") as out:
        for mode, task in jobs:
            if args.suite == "debug":
                row = evals.debug_task(model, designs[task["design"]], task, mode, options)
                state = "fixed" if row["correct"] else "WRONG" if row["accepted"] else "open"
            elif args.suite == "ppa":
                row = ideas.explore(model, blocks[task], mode, args.rounds, options).as_dict() | {"model": model.name}
                row |= {"id": task, "mode": mode, "seconds": sum(i["seconds"] for i in row["ideas"])}
                state = f"area {row['area_change']:+.0f}% delay {row['delay_change']:+.0f}%"
            else:
                row = evals.verilog_task(model, dataset, task, args.rounds, options)
                state = f"passed in round {row['passed_at']}" if row["passed_at"] else "failed"
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(f"{row['id']:32s} {mode:6s} {state:24s} {row['completion_tokens']:6d} tokens {row['seconds']:7.1f} s", flush=True)
    return 0


def cmd_signoff(args: argparse.Namespace) -> int:
    """Measures accepted PPA ideas again with OpenSTA and gate-level power, and proves them once more."""
    studies = []
    for row in (json.loads(line) for path in args.files for line in Path(path).read_text(encoding="utf-8").splitlines()):
        design = rtl.load(ROOT / "designs" / "ppa" / row["design"])
        changed = design.with_rtl(row["rtl"])
        base, best = ppa.measure(design, signoff=True), ppa.measure(changed, signoff=True)
        proof = formal.equivalent(changed, design.rtl, timeout=300)
        accepted = [i for i in row["ideas"] if i["status"] == "improved"]
        study = {
            "design": row["design"], "goal": row["goal"], "model": row["model"], "ideas": len(row["ideas"]), "accepted": len(accepted),
            "proof": proof.status, "base": base.as_dict(), "best": best.as_dict(),
            "area_change": round(ideas.change(best.area_um2, base.area_um2), 1),
            "delay_change": round(ideas.change(best.delay_ps, base.delay_ps), 1),
            "power_change": round(ideas.change(best.power_uw or 0, base.power_uw or 0), 1),
            "idea": accepted[-1]["text"] if accepted else "", "rtl": row["rtl"] if accepted else "",
        }  # fmt: skip
        studies.append(study)
        shown = ("design", "goal", "proof", "area_change", "delay_change", "power_change")
        print({k: study[k] for k in shown}, flush=True)
    studies.sort(key=lambda s: (s["goal"], s["design"]))
    gains = {goal: sorted(s[f"{goal}_change"] for s in studies if s["goal"] == goal) for goal in ("area", "delay")}
    report = {
        "library": "ASAP7 7 nm, typical corner", "studies": studies,
        "ideas_tried": sum(s["ideas"] for s in studies), "ideas_accepted": sum(s["accepted"] for s in studies),
        "mean_change": {goal: round(sum(v) / len(v), 1) for goal, v in gains.items() if v},
        "best_change": {goal: v[0] for goal, v in gains.items() if v},
    }  # fmt: skip
    Path(args.out).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n")
    print({k: v for k, v in report.items() if k != "studies"})
    return 0 if all(s["proof"] == "proven" for s in studies) else 1


def cmd_summarize(args: argparse.Namespace) -> int:
    rows = [json.loads(line) for path in args.files for line in Path(path).read_text(encoding="utf-8").splitlines()]
    text = json.dumps(evals.summarize(rows), indent=1)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="slackline", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, run: Any, *arguments: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=(run.__doc__ or "").splitlines()[0] if run.__doc__ else None)
        for argument in arguments:
            sub.add_argument(argument)
        sub.set_defaults(run=run)
        return sub

    def model_arguments(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--url", help="OpenAI-compatible server, default $SLACKLINE_LLM_URL")
        sub.add_argument("--model", help="model name, default $SLACKLINE_LLM_MODEL")
        sub.add_argument("--options", default=os.environ.get("SLACKLINE_LLM_OPTIONS", "{}"), help="extra request fields (JSON)")

    s = add("sim", cmd_sim, "design")
    s.add_argument("--rtl")
    s.add_argument("--seeds", type=int, default=3)
    add("equiv", cmd_equiv, "design", "rtl")
    s = add("debug", cmd_debug, "design", "rtl")
    s.add_argument("--out")
    model_arguments(s)
    s = add("ppa", cmd_ppa)
    s.add_argument("designs", nargs="*")
    s.add_argument("--quick", action="store_true", help="without OpenSTA")
    s.add_argument("--golden", help="JSON file with accepted values")
    s.add_argument("--tolerance", type=float, default=2.0, help="allowed growth in percent")
    s.add_argument("--out")
    s = add("idea", cmd_idea, "design", "rtl")
    s.add_argument("--goal", choices=["delay", "area"], default="delay")
    s = add("regress", cmd_regress)
    s.add_argument("designs", nargs="*")
    s.add_argument("--seeds", type=int, default=10)
    s.add_argument("--name", default="regression")
    s.add_argument("--revision", default="")
    s.add_argument("--workers", type=int, default=os.cpu_count() or 4, help="0 leaves the work to other machines")
    s.add_argument("--logs", help="directory for the logs of failed jobs")
    s.add_argument("--out")
    s.add_argument("--db", help="default $SLACKLINE_DB or sqlite:///slackline.db")
    s = add("worker", cmd_worker)
    s.add_argument("--slots", type=int, default=os.cpu_count() or 4)
    s.add_argument("--drain", action="store_true", help="stop when the queue is empty")
    s.add_argument("--db")
    s = add("serve", cmd_serve)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--db")
    add("mcp", cmd_mcp)
    s = add("eval", cmd_eval)
    s.add_argument("suite", choices=["debug", "verilog", "ppa"])
    s.add_argument("--modes", default="log,trace,agent")
    s.add_argument("--dataset", default="verilog-eval/dataset_spec-to-rtl")
    s.add_argument("--rounds", type=int, default=5)
    s.add_argument("--shard", default="1/1")
    s.add_argument("--limit", type=int)
    s.add_argument("--out", default="results.jsonl")
    model_arguments(s)
    s = add("signoff", cmd_signoff)
    s.add_argument("files", nargs="+", help="results of the ppa benchmark")
    s.add_argument("--out", default="ppa.json")
    s = add("summarize", cmd_summarize)
    s.add_argument("files", nargs="+")
    s.add_argument("--out")

    args = parser.parse_args(argv)
    code: int = args.run(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
