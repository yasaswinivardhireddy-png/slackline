"""Post-training of a small open model on simulator-verified bug fixes: LoRA with SFT, then DPO.

    python -m training.train sft --model Qwen/Qwen2.5-Coder-0.5B-Instruct --data data/sft.jsonl --out adapters/sft
    python -m training.train dpo --model ... --adapter adapters/sft --data data/pairs.jsonl --out adapters/dpo

LoRA is written out here because it is short, and because the training then needs nothing but PyTorch and transformers.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import time
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn
from transformers import AutoModelForCausalLM, AutoTokenizer

from .dataset import SYSTEM

TARGETS = ("q_proj", "k_proj", "v_proj", "o_proj", "up_proj", "down_proj", "gate_proj")


class LoraLinear(nn.Module):
    """A frozen linear layer plus a trainable low-rank update."""

    def __init__(self, base: nn.Linear, rank: int, alpha: float) -> None:
        super().__init__()
        self.base = base
        self.scale = alpha / rank
        self.a = nn.Parameter(torch.empty(rank, base.in_features, dtype=base.weight.dtype))
        self.b = nn.Parameter(torch.zeros(base.out_features, rank, dtype=base.weight.dtype))
        nn.init.kaiming_uniform_(self.a, a=math.sqrt(5))
        self.enabled = True

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out: torch.Tensor = self.base(x)
        return out + F.linear(F.linear(x, self.a), self.b) * self.scale if self.enabled else out


def add_lora(model: nn.Module, rank: int = 16, alpha: float = 32.0) -> list[LoraLinear]:
    for p in model.parameters():
        p.requires_grad_(False)
    layers = []
    for module in list(model.modules()):
        for name, child in list(module.named_children()):
            if name in TARGETS and isinstance(child, nn.Linear):
                layer = LoraLinear(child, rank, alpha)
                setattr(module, name, layer)
                layers.append(layer)
    return layers


def save_adapter(layers: list[LoraLinear], path: Path, info: dict[str, Any]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    torch.save([(x.a.detach().half(), x.b.detach().half()) for x in layers], path / "adapter.pt")
    (path / "info.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")


def load_adapter(layers: list[LoraLinear], path: Path) -> None:
    for layer, (a, b) in zip(layers, torch.load(path / "adapter.pt", weights_only=True), strict=True):
        layer.a.data.copy_(a)
        layer.b.data.copy_(b)


def merge_lora(layers: list[LoraLinear]) -> None:
    """Folds the adapter into the weights, which makes sampling faster."""
    for x in layers:
        x.base.weight.data += (x.b.data @ x.a.data) * x.scale
        x.enabled = False


def load(model: str) -> tuple[Any, Any]:
    tokenizer = AutoTokenizer.from_pretrained(model)
    return AutoModelForCausalLM.from_pretrained(model, dtype=torch.float32), tokenizer


def encode(tokenizer: Any, prompt: str, answer: str) -> tuple[list[int], int]:
    """Token ids of the whole exchange and the length of its prompt part."""
    chat = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    head = tokenizer.apply_chat_template(chat, tokenize=False, add_generation_prompt=True)
    start = tokenizer(head, add_special_tokens=False)["input_ids"]
    return start + tokenizer(answer + "<|im_end|>", add_special_tokens=False)["input_ids"], len(start)


def batches(items: list[tuple[list[int], int]], size: int, rng: random.Random) -> list[list[int]]:
    """Index batches with similar lengths, so that little is padded."""
    order = sorted(range(len(items)), key=lambda i: len(items[i][0]) + rng.random() * 40)
    groups = [order[i : i + size] for i in range(0, len(order), size)]
    rng.shuffle(groups)
    return groups


def collate(items: list[tuple[list[int], int]], pad: int) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    width = max(len(ids) for ids, _ in items)
    ids = torch.full((len(items), width), pad)
    mask = torch.zeros((len(items), width), dtype=torch.long)
    labels = torch.full((len(items), width), -100)
    for i, (tokens, start) in enumerate(items):
        ids[i, : len(tokens)] = torch.tensor(tokens)
        mask[i, : len(tokens)] = 1
        labels[i, start : len(tokens)] = torch.tensor(tokens[start:])
    return ids, mask, labels


def answer_logps(model: Any, ids: torch.Tensor, mask: torch.Tensor, labels: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Summed log-probability of each answer, and its number of tokens. Only answer positions pass the output layer."""
    hidden = model.model(input_ids=ids, attention_mask=mask).last_hidden_state[:, :-1]
    target = labels[:, 1:]
    keep = target != -100
    logps = F.log_softmax(model.lm_head(hidden[keep]).float(), dim=-1).gather(1, target[keep][:, None])[:, 0]
    rows = keep.nonzero()[:, 0]
    return torch.zeros(ids.shape[0]).index_add(0, rows, logps), keep.sum(1)


def optimizer_for(layers: list[LoraLinear], rate: float, steps: int) -> tuple[torch.optim.Optimizer, Any]:
    parameters = [p for x in layers for p in (x.a, x.b)]
    optimizer = torch.optim.AdamW(parameters, lr=rate, weight_decay=0.0)
    warmup = max(1, steps // 20)
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda s: min((s + 1) / warmup, 0.5 * (1 + math.cos(math.pi * min(1.0, s / steps))))
    )
    return optimizer, schedule


def run_sft(args: argparse.Namespace) -> None:
    model, tokenizer = load(args.model)
    layers = add_lora(model, args.rank)
    rows = [json.loads(line) for line in args.data.read_text(encoding="utf-8").splitlines()]
    items = [encode(tokenizer, r["prompt"], r["answer"]) for r in rows]
    items = [x for x in items if len(x[0]) <= args.max_tokens]
    rng = random.Random(0)
    steps = args.epochs * math.ceil(len(items) / args.batch)
    optimizer, schedule = optimizer_for(layers, args.rate, steps)
    print(f"SFT: {len(items)} examples, {sum(len(x[0]) for x in items)} tokens per epoch, {steps} steps", flush=True)
    history, started, step = [], time.time(), 0
    for epoch in range(args.epochs):
        for group in batches(items, args.batch, rng):
            ids, mask, labels = collate([items[i] for i in group], tokenizer.pad_token_id)
            logps, counts = answer_logps(model, ids, mask, labels)
            loss = -(logps.sum() / counts.sum())
            loss.backward()
            torch.nn.utils.clip_grad_norm_([p for x in layers for p in (x.a, x.b)], 1.0)
            optimizer.step()
            schedule.step()
            optimizer.zero_grad()
            step += 1
            history.append(round(loss.item(), 4))
            if step % 10 == 0:
                print(f"step {step}/{steps} epoch {epoch + 1} loss {sum(history[-10:]) / 10:.4f} {time.time() - started:.0f} s", flush=True)
    save_adapter(layers, args.out, {"method": "sft", "examples": len(items), "epochs": args.epochs, "loss": history,
                                    "seconds": round(time.time() - started)})  # fmt: skip


def run_dpo(args: argparse.Namespace) -> None:
    """Direct preference optimization. The chosen answer passed the simulation and the rejected one did not."""
    model, tokenizer = load(args.model)
    layers = add_lora(model, args.rank)
    load_adapter(layers, args.adapter)
    rows = [json.loads(line) for line in args.data.read_text(encoding="utf-8").splitlines()]
    pairs = [(encode(tokenizer, r["prompt"], r["chosen"]), encode(tokenizer, r["prompt"], r["rejected"])) for r in rows]
    pairs = [p for p in pairs if max(len(p[0][0]), len(p[1][0])) <= args.max_tokens]
    rng = random.Random(0)
    half = max(1, args.batch // 2)

    def logps(group: list[int]) -> torch.Tensor:
        batch = collate([pairs[i][0] for i in group] + [pairs[i][1] for i in group], tokenizer.pad_token_id)
        return answer_logps(model, *batch)[0]

    # The reference is the SFT model, so its log-probabilities can be computed once before training.
    started = time.time()
    reference: dict[int, tuple[float, float]] = {}
    with torch.no_grad():
        for group in batches([p[0] for p in pairs], half, rng):
            values = logps(group).tolist()
            for k, i in enumerate(group):
                reference[i] = (values[k], values[k + len(group)])
    steps = args.epochs * math.ceil(len(pairs) / half)
    optimizer, schedule = optimizer_for(layers, args.rate, steps)
    print(f"DPO: {len(pairs)} pairs, {steps} steps, reference after {time.time() - started:.0f} s", flush=True)
    history, step = [], 0
    for _ in range(args.epochs):
        for group in batches([p[0] for p in pairs], half, rng):
            now = logps(group)
            chosen, rejected = now[: len(group)], now[len(group) :]
            ref = torch.tensor([reference[i] for i in group])
            margin = (chosen - rejected) - (ref[:, 0] - ref[:, 1])
            # The small SFT term keeps the chosen answers likely, which plain DPO does not guarantee.
            loss = -F.logsigmoid(args.beta * margin).mean() - args.anchor * chosen.mean() / 20
            loss.backward()
            torch.nn.utils.clip_grad_norm_([p for x in layers for p in (x.a, x.b)], 1.0)
            optimizer.step()
            schedule.step()
            optimizer.zero_grad()
            step += 1
            history.append(round(loss.item(), 4))
            if step % 10 == 0:
                print(f"step {step}/{steps} loss {sum(history[-10:]) / 10:.4f} {time.time() - started:.0f} s", flush=True)
    save_adapter(layers, args.out, {"method": "dpo", "pairs": len(pairs), "epochs": args.epochs, "loss": history,
                                    "seconds": round(time.time() - started)})  # fmt: skip


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("method", choices=["sft", "dpo"])
    parser.add_argument("--model", default="Qwen/Qwen2.5-Coder-0.5B-Instruct")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--rate", type=float, default=2e-4)
    parser.add_argument("--beta", type=float, default=0.1)
    parser.add_argument("--anchor", type=float, default=0.2)
    parser.add_argument("--max-tokens", type=int, default=900)
    parser.add_argument("--threads", type=int, default=0)
    options = parser.parse_args()
    if options.threads:
        torch.set_num_threads(options.threads)
    torch.manual_seed(0)
    (run_sft if options.method == "sft" else run_dpo)(options)
