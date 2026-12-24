"""Samples fixes from the model and lets the simulator grade them.

    python -m training.sample eval  --model ... --adapter adapters/sft --out results/sft.json     # benchmark, held-out designs
    python -m training.sample pairs --model ... --adapter adapters/sft --data data/sft.jsonl --out data/pairs.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import torch

from slackline import evals, rtl, sim

from .dataset import ROOT, SYSTEM, benchmark, parse_answer
from .train import add_lora, load, load_adapter, merge_lora


@torch.no_grad()
def generate(model: Any, tokenizer: Any, prompts: list[str], samples: int, temperature: float, batch: int) -> list[list[str]]:
    """Greedy answer first, then samples. Prompts of similar length share a batch."""
    tokenizer.padding_side = "left"
    texts = [
        tokenizer.apply_chat_template(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": p}], tokenize=False, add_generation_prompt=True
        )
        for p in prompts
    ]
    out: list[list[str]] = [[] for _ in prompts]
    order = sorted(range(len(prompts)), key=lambda i: len(texts[i]))
    for start in range(0, len(order), batch):
        group = order[start : start + batch]
        inputs = tokenizer([texts[i] for i in group], return_tensors="pt", padding=True, add_special_tokens=False)
        width = inputs["input_ids"].shape[1]
        plans: list[dict[str, Any]] = [{"do_sample": False}]
        if samples:
            plans.append({"do_sample": True, "temperature": temperature, "top_p": 0.95, "num_return_sequences": samples})
        for plan in plans:
            ids = model.generate(**inputs, max_new_tokens=72, pad_token_id=tokenizer.pad_token_id, **plan)
            each = plan.get("num_return_sequences", 1)
            decoded = tokenizer.batch_decode(ids[:, width:], skip_special_tokens=True)
            for k, i in enumerate(group):
                out[i] += [t.strip().splitlines()[0] if t.strip() else "" for t in decoded[k * each : (k + 1) * each]]
        print(f"sampled {min(start + batch, len(order))}/{len(order)}", flush=True)
    return out


def grade(design: rtl.Design, broken: str, text: str, cycles: int = 1500) -> bool:
    patched = parse_answer(design.with_rtl(broken), text)
    if patched is None:
        return False
    try:
        return sim.regress(design.with_rtl(patched), design.rtl, [1, 2], cycles).passed
    except rtl.ElaborationError:
        return False


def run_eval(args: argparse.Namespace, model: Any, tokenizer: Any) -> None:
    tasks = benchmark(args.limit)
    designs = evals.bench_designs(ROOT / "designs" / "bench")
    started = time.time()
    answers = generate(model, tokenizer, [t["prompt"] for t in tasks], args.samples, args.temperature, args.batch)
    sampling = time.time() - started

    def first_correct(job: tuple[dict[str, Any], list[str]]) -> dict[str, Any]:
        """Tries the greedy answer and then distinct samples, as the agent does. An accepted fix is judged independently."""
        task, texts = job
        design = designs[task["design"]]
        broken = evals.broken_rtl(design, task)
        tried: list[str] = []
        for n, text in enumerate(texts, 1):
            if text in tried:
                continue
            tried.append(text)
            if grade(design, broken, text, 2000):
                correct, note = evals.judge(design, parse_answer(design.with_rtl(broken), text) or "")
                return {"id": task["id"], "kind": task["kind"], "sample": n, "simulated": len(tried), "correct": correct,
                        "note": note, "fix": text}  # fmt: skip
        return {"id": task["id"], "kind": task["kind"], "sample": 0, "simulated": len(tried), "correct": False, "note": "",
                "fix": ""}  # fmt: skip

    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(first_correct, zip(tasks, answers, strict=True)))
    n = len(rows)
    report = {
        "suite": "small-model", "adapter": str(args.adapter or "base"), "tasks": n,
        "first_answer": round(100 * sum(r["correct"] and r["sample"] == 1 for r in rows) / n, 1),
        f"within_{args.samples + 1}": round(100 * sum(r["correct"] for r in rows) / n, 1),
        "accepted_but_wrong": sum(r["sample"] > 0 and not r["correct"] for r in rows),
        "simulations_per_task": round(sum(r["simulated"] for r in rows) / n, 1),
        "sampling_seconds_per_task": round(sampling / n, 2), "rows": rows,
    }  # fmt: skip
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n")
    print({k: v for k, v in report.items() if k != "rows"}, flush=True)


def run_pairs(args: argparse.Namespace, model: Any, tokenizer: Any) -> None:
    """Preference pairs from the model's own mistakes: a verified fix against an answer that fails the simulation."""
    rows = [json.loads(line) for line in args.data.read_text(encoding="utf-8").splitlines()]
    random.Random(1).shuffle(rows)
    rows = rows[: args.limit]
    blocks = {d.name: d for d in rtl.split_modules(ROOT / "designs" / "train" / "blocks.sv")}
    answers = generate(model, tokenizer, [r["prompt"] for r in rows], args.samples, args.temperature, args.batch)

    def pair(job: tuple[dict[str, Any], list[str]]) -> dict[str, Any] | None:
        row, texts = job
        design = blocks[row["design"]]
        source = design.rtl.splitlines()
        source[row["line"] - 1] = row["wrong"]
        broken = "\n".join(source) + "\n"
        for text in dict.fromkeys(texts):
            if text and text != row["answer"] and not grade(design, broken, text):
                return {"design": row["design"], "prompt": row["prompt"], "chosen": row["answer"], "rejected": text}
        return None

    with ThreadPoolExecutor(args.workers) as pool:
        pairs = [p for p in pool.map(pair, zip(rows, answers, strict=True)) if p]
    args.out.write_text("".join(json.dumps(p) + "\n" for p in pairs), encoding="utf-8", newline="\n")
    print(f"{len(pairs)} preference pairs from {len(rows)} training bugs", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["eval", "pairs"])
    parser.add_argument("--model", default="Qwen/Qwen2.5-Coder-0.5B-Instruct")
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data/sft.jsonl"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=7, help="samples in addition to the greedy answer")
    parser.add_argument("--temperature", type=float, default=0.8)
    parser.add_argument("--batch", type=int, default=12)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--threads", type=int, default=0)
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 4)
    options = parser.parse_args()
    if options.threads:
        torch.set_num_threads(options.threads)
    torch.manual_seed(0)
    net, tok = load(options.model)
    if options.adapter:
        lora = add_lora(net, options.rank)
        load_adapter(lora, options.adapter)
        merge_lora(lora)
    net.eval()
    (run_eval if options.action == "eval" else run_pairs)(options, net, tok)
