"""Command line: slackline <command>."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import agent, evals, formal, rtl, sim, trace
from .llm import OpenAIModel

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


def cmd_eval(args: argparse.Namespace) -> int:
    """Runs one shard of a benchmark and appends one JSON line for each task."""
    model, options = _model(args), _options(args)
    jobs: list[tuple[str, Any]] = []
    if args.suite == "debug":
        designs = evals.bench_designs(BENCH)
        tasks = evals.shard(evals.load_bugs(BENCH), args.shard)[: args.limit]
        jobs = [(mode, task) for task in tasks for mode in args.modes.split(",")]
    else:
        dataset = Path(args.dataset)
        names = sorted(p.name.removesuffix("_prompt.txt") for p in dataset.glob("*_prompt.txt"))
        jobs = [("agent", name) for name in evals.shard(names, args.shard)[: args.limit]]
    with open(args.out, "a", encoding="utf-8", newline="\n") as out:
        for mode, task in jobs:
            if args.suite == "debug":
                row = evals.debug_task(model, designs[task["design"]], task, mode, options)
                state = "fixed" if row["correct"] else "WRONG" if row["accepted"] else "open"
            else:
                row = evals.verilog_task(model, dataset, task, args.rounds, options)
                state = f"passed in round {row['passed_at']}" if row["passed_at"] else "failed"
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(f"{row['id']:32s} {mode:6s} {state:24s} {row['completion_tokens']:6d} tokens {row['seconds']:7.1f} s", flush=True)
    return 0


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
    s = add("eval", cmd_eval)
    s.add_argument("suite", choices=["debug", "verilog", "ppa"])
    s.add_argument("--modes", default="log,trace,agent")
    s.add_argument("--dataset", default="verilog-eval/dataset_spec-to-rtl")
    s.add_argument("--rounds", type=int, default=5)
    s.add_argument("--shard", default="1/1")
    s.add_argument("--limit", type=int)
    s.add_argument("--out", default="results.jsonl")
    model_arguments(s)
    s = add("summarize", cmd_summarize)
    s.add_argument("files", nargs="+")
    s.add_argument("--out")

    args = parser.parse_args(argv)
    code: int = args.run(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
