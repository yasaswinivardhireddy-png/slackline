"""PPA idea harness: try a rewrite of a block, prove that it does the same, and measure what it is worth.

An idea can come from an engineer or from a model. Both go through evaluate(), so their numbers can be compared.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from . import formal, sim, tools
from .evals import module_from
from .llm import ChatModel, ModelError
from .ppa import Ppa, SynthesisError, measure
from .rtl import Design, ElaborationError, plain_verilog, structural_errors
from .wave import show

LIMITS = {"area": 1.25, "delay": 1.25}  # The other metric may get at most 25% worse.

SYSTEM = """You are a microarchitect who improves the power, performance and area of RTL blocks.
You get a block, its synthesis results on a 7 nm library and a goal. Answer with one better version of the block.
- It must be combinationally or cycle-for-cycle equivalent. It is checked by formal proof, and a wrong rewrite is worthless.
- Keep the module name and ports. Write plain synthesizable SystemVerilog that Yosys accepts.
- Change the structure, not the style: synthesis already does local logic optimization. Think of balanced trees, carry-save
  and parallel-prefix structures, sharing of adders between operations, masks instead of shifters, and early selection.
Answer with one sentence that starts with "Idea:" and then the complete module in one ```verilog block."""


@dataclass
class Idea:
    text: str
    status: str  # improved, no gain, not equivalent, not proven, invalid, tool error, model error
    ppa: Ppa | None = None
    detail: str = ""
    rtl: str = ""
    seconds: float = 0.0

    def summary(self, base: Ppa) -> str:
        if not self.ppa:
            return f"{self.status}. {self.detail}"
        area, delay = change(self.ppa.area_um2, base.area_um2), change(self.ppa.delay_ps, base.delay_ps)
        return f"{self.status}: area {area:+.1f}%, delay {delay:+.1f}% against the original"


@dataclass
class Study:
    design: str
    goal: str
    base: Ppa
    best: Ppa
    best_rtl: str
    ideas: list[Idea] = field(default_factory=list)
    tokens: tuple[int, int] = (0, 0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "suite": "ppa", "design": self.design, "goal": self.goal, "base": self.base.as_dict(), "best": self.best.as_dict(),
            "area_change": round(change(self.best.area_um2, self.base.area_um2), 1),
            "delay_change": round(change(self.best.delay_ps, self.base.delay_ps), 1),
            "ideas": [{"text": i.text, "status": i.status, "ppa": i.ppa.as_dict() if i.ppa else None, "detail": i.detail,
                       "seconds": round(i.seconds, 1), "rtl": i.rtl} for i in self.ideas],
            "prompt_tokens": self.tokens[0], "completion_tokens": self.tokens[1], "rtl": self.best_rtl,
        }  # fmt: skip


def change(new: float, old: float) -> float:
    return 100.0 * (new - old) / old if old else 0.0


def better(new: Ppa, old: Ppa, base: Ppa, goal: str) -> bool:
    if goal == "area":
        return new.area_um2 < 0.995 * old.area_um2 and new.delay_ps <= LIMITS[goal] * base.delay_ps
    return new.delay_ps < 0.995 * old.delay_ps and new.area_um2 <= LIMITS[goal] * base.area_um2


def counterexample(design: Design, result: sim.SimResult) -> str:
    """The inputs of the first wrong output, so that the author of an idea can follow the mistake."""
    if not result.mismatches or not result.wave:
        return result.log[-300:]
    first = result.mismatches[0]
    inputs = ", ".join(f"{p.name}={show(result.wave.at(p.name, first.cycle))}" for p in design.inputs)
    return f"With {inputs} the output {first.signal} must be 0x{first.expected}, but it is 0x{first.got}."


def evaluate(design: Design, rtl: str, best: Ppa, base: Ppa, goal: str, text: str = "", timeout: float = 90.0) -> Idea:
    """Checks one idea. Cheap checks come first: elaboration, then synthesis, and the proof only when there is a gain."""
    started = time.perf_counter()
    rtl = rtl.encode("ascii", "replace").decode()  # Typographic characters in comments confuse some tools.
    candidate = design.with_rtl(rtl)

    def result(status: str, ppa: Ppa | None = None, detail: str = "") -> Idea:
        return Idea(text, status, ppa, detail, rtl, time.perf_counter() - started)

    if not re.search(rf"\bmodule\s+{design.name}\b.*\bendmodule\b", rtl, re.S):
        return result("invalid", detail=f"The answer has no complete module {design.name}.")
    try:
        try:
            ports = candidate.ports
        except ElaborationError:
            rtl = plain_verilog(rtl, design.name)
            candidate = design.with_rtl(rtl)
            ports = candidate.ports
        if ports != design.ports:
            return result("invalid", detail="The ports changed.")
        if problem := structural_errors(rtl, design.name):
            return result("invalid", detail=problem)
        ppa = measure(candidate, signoff=False)
    except (ElaborationError, SynthesisError) as error:
        return result("invalid", detail=str(error)[-400:])
    except tools.ToolError as error:
        return result("tool error", detail=str(error)[-400:])
    if not better(ppa, best, base, goal):
        return result("no gain", ppa)
    # The simulation is independent of the proof tools, and its first mismatch shows the model what to repair.
    simulated = sim.regress(candidate, design.rtl, range(1, 4))
    if simulated.status == "compile_error":
        return result("invalid", detail=simulated.log[-400:])
    if not simulated.passed:
        return result("not equivalent", detail=counterexample(design, simulated))
    proof = formal.equivalent(candidate, design.rtl, timeout=timeout)
    if proof.status == "refuted":
        return result("not equivalent", detail="The formal check found inputs with a different output.")
    if proof.status != "proven":
        return result("not proven", ppa, "The proof ran out of time, so the idea is not accepted.")
    return result("improved", ppa)


def explore(model: ChatModel, design: Design, goal: str, rounds: int = 5, options: dict[str, Any] | None = None) -> Study:
    """Lets a model propose ideas one after another. It sees the measured result of every earlier idea."""
    base = measure(design, signoff=False)
    study = Study(design.name, goal, base, base, design.rtl)
    wanted = {
        "area": f"smaller area. The delay may grow to at most {LIMITS[goal] * base.delay_ps:.0f} ps.",
        "delay": f"shorter critical path. The area may grow to at most {LIMITS[goal] * base.area_um2:.1f} um2.",
    }[goal]
    tokens = [0, 0]
    for _ in range(rounds):
        log = "\n".join(f"{n}. {i.text or 'Idea'} -> {i.summary(base)}" for n, i in enumerate(study.ideas, 1))
        last = next((i for i in study.ideas[-1:] if i.rtl and i.status in ("invalid", "not equivalent")), None)
        prompt = (
            f"Goal: {wanted}\nOriginal: area {base.area_um2} um2, delay {base.delay_ps} ps.\n"
            + (f"Best so far: area {study.best.area_um2} um2, delay {study.best.delay_ps} ps.\n" if study.best != base else "")
            + (f"\nIdeas that were already tried:\n{log}\nPropose something different, or repair an idea that failed.\n" if log else "")
            + f"\n```verilog\n{study.best_rtl}```\n"
            + (f"\nYour last version is wrong. Repair it, unless you have a better idea:\n```verilog\n{last.rtl}```\n" if last else "")
        )
        try:
            reply = model.chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], **(options or {}))
        except ModelError as error:
            study.ideas.append(Idea("", "model error", detail=str(error)[:300]))
            continue
        tokens[0] += reply.prompt_tokens
        tokens[1] += reply.completion_tokens
        stated = re.findall(r"Idea:[\s*_]*([^\n`]+)", reply.text)  # Sometimes the text starts on the next line.
        text = stated[-1].strip()[:300] if stated else ""
        idea = evaluate(design, module_from(reply.text), study.best, base, goal, text)
        study.ideas.append(idea)
        if idea.status == "improved" and idea.ppa:
            study.best, study.best_rtl = idea.ppa, idea.rtl
    study.tokens = (tokens[0], tokens[1])
    return study
