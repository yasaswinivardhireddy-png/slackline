"""The debug agent: takes a failing simulation to a verified patch.

The model never decides that a bug is fixed. It proposes edits, and an edit is accepted only when it compiles, passes every
simulation seed and keeps all assertions proven.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import formal, trace
from . import wave as wv
from .llm import ChatModel, Reply
from .rtl import Design, ElaborationError
from .sim import SimResult, regress

MAX_CHANGED_LINES = 12

SYSTEM = """You debug RTL for a chip design team. A simulation of one block disagrees with its reference model.
Find the root cause and repair the block with the smallest edit that makes it follow its specification.
Rules:
- The specification is right and the RTL is wrong. There is one root cause, usually on one line.
- Line numbers refer to the RTL listing. An edit replaces the lines first_line to last_line with new code.
- Do not change the module header, and do not rewrite code that is already correct.
- Never special-case the failing cycle or its values. The fix is also checked with other stimulus and by formal proof.
Work by calling the tools. Call propose_fix as soon as you know the cause."""

PROPOSE = {
    "type": "function",
    "function": {
        "name": "propose_fix",
        "description": "Apply edits to the RTL and verify them with lint, simulation and formal proof.",
        "parameters": {
            "type": "object",
            "properties": {
                "root_cause": {"type": "string", "description": "One sentence: what is wrong and why it causes the failure."},
                "edits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "first_line": {"type": "integer"},
                            "last_line": {"type": "integer"},
                            "code": {"type": "string", "description": "Complete new text of these lines, without line numbers."},
                        },
                        "required": ["first_line", "last_line", "code"],
                    },
                },
            },
            "required": ["root_cause", "edits"],
        },
    },
}
WAVE = {
    "type": "function",
    "function": {
        "name": "show_wave",
        "description": "Show the values of signals over a range of clock cycles (at most 24).",
        "parameters": {
            "type": "object",
            "properties": {
                "signals": {"type": "array", "items": {"type": "string"}},
                "first_cycle": {"type": "integer"},
                "last_cycle": {"type": "integer"},
            },
            "required": ["signals", "first_cycle", "last_cycle"],
        },
    },
}
TRACE = {
    "type": "function",
    "function": {
        "name": "trace_signal",
        "description": "List the signals and statements that drive a signal, through up to two registers.",
        "parameters": {"type": "object", "properties": {"signal": {"type": "string"}}, "required": ["signal"]},
    },
}
SEARCH = {
    "type": "function",
    "function": {
        "name": "search_docs",
        "description": "Search specifications, coding guidelines and earlier fixes.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
}


@dataclass
class Step:
    action: str
    detail: str
    result: str
    seconds: float
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class Outcome:
    fixed: bool
    rtl: str
    root_cause: str = ""
    patches: int = 0
    steps: list[Step] = field(default_factory=list)
    reason: str = ""

    @property
    def tokens(self) -> tuple[int, int]:
        return sum(s.prompt_tokens for s in self.steps), sum(s.completion_tokens for s in self.steps)


class PatchError(ValueError):
    pass


def apply_edits(rtl: str, edits: list[dict[str, Any]]) -> str:
    """Applies line edits from the bottom up. The module header and large rewrites are off limits."""
    source = rtl.splitlines()
    header = next((i + 1 for i, line in enumerate(source) if line.strip().startswith(");")), 0)
    if not edits:
        raise PatchError("no edits given")
    changed = 0
    try:
        spans = sorted(((int(e["first_line"]), int(e["last_line"]), str(e["code"])) for e in edits), reverse=True)
    except (KeyError, TypeError, ValueError) as error:
        raise PatchError("every edit needs first_line, last_line and code") from error
    above = len(source) + 1
    for first, last, code in spans:
        if not header < first <= last <= len(source):
            raise PatchError(f"lines {first} to {last} are outside the module body ({header + 1} to {len(source)})")
        if last >= above:
            raise PatchError("edits overlap")
        above = first
        new = [re.sub(r"^\s*\d+(?: {2}|\t)(?=\s*\S)", "", line) for line in code.rstrip("\n").splitlines()]
        if len(new) == 1 and first == last and new[0] == new[0].lstrip():
            old = source[first - 1]
            new[0] = old[: len(old) - len(old.lstrip())] + new[0]
        changed += max(len(new), last - first + 1)
        source[first - 1 : last] = new
    if changed > MAX_CHANGED_LINES:
        raise PatchError(f"{changed} changed lines; a fix may change at most {MAX_CHANGED_LINES}")
    return "\n".join(source) + "\n"


@dataclass
class Verdict:
    accepted: bool
    stage: str
    result: SimResult | None = None
    message: str = ""


def verify(design: Design, reference: str, seeds: range, cycles: int = 2000) -> Verdict:
    """The gates that every patch has to pass: it compiles, simulates correctly and keeps its assertions."""
    try:
        header = [(p.name, p.direction, p.width) for p in design.ports]
        if header != [(p.name, p.direction, p.width) for p in design.with_rtl(reference).ports]:
            return Verdict(False, "lint", message="the ports changed")
    except ElaborationError as error:
        return Verdict(False, "lint", message=str(error)[-600:])
    result = regress(design, reference, seeds, cycles)
    if not result.passed:
        return Verdict(False, "simulation", result)
    proof = formal.check_properties(design)
    if proof and not proof.holds:
        return Verdict(False, "formal", result, f"assertion violated or not proven: {proof.detail}")
    return Verdict(True, "formal" if proof else "simulation", result)


class DebugAgent:
    def __init__(
        self,
        model: ChatModel,
        search: Callable[[str], str] | None = None,
        max_turns: int = 8,
        max_patches: int = 4,
        seeds: range = range(1, 4),
        use_trace: bool = True,
        options: dict[str, Any] | None = None,
        efforts: tuple[str, ...] = (),
        on_step: Callable[[Step], None] | None = None,
    ) -> None:
        self.model, self.search, self.max_turns, self.max_patches = model, search, max_turns, max_patches
        self.seeds, self.use_trace, self.options, self.on_step = seeds, use_trace, options or {}, on_step
        self.efforts = efforts

    def run(self, design: Design, reference: str) -> Outcome:
        """Debugs design.rtl. The reference model is only ever simulated; its source is never shown to the model."""
        failing = regress(design, reference, self.seeds)
        outcome = Outcome(False, design.rtl)
        if failing.passed:
            outcome.reason = "the simulation passes"
            return outcome
        tools = [PROPOSE]
        if self.max_turns > 1:
            tools += [WAVE, TRACE] + ([SEARCH] if self.search else [])
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": self._briefing(design, failing)},
        ]
        current = failing  # Waveform questions are about the latest simulation.
        for _ in range(self.max_turns):
            reply = self.model.chat(messages, tools, **self._request(outcome.patches))
            messages.append(reply.message or {"role": "assistant", "content": reply.text})
            if not reply.calls:
                self._log(outcome, Step("answer", reply.text[:300], "no tool call", reply.seconds), reply)
                messages.append({"role": "user", "content": "Call propose_fix with your edit."})
                continue
            for i, call in enumerate(reply.calls):
                started = time.perf_counter()
                if call.name == "propose_fix":
                    outcome.patches += 1
                    text, verdict = self._try(design, reference, call.arguments)
                    if verdict and verdict.accepted:
                        outcome.fixed = True
                        outcome.rtl = apply_edits(design.rtl, call.arguments["edits"])
                        outcome.root_cause = str(call.arguments.get("root_cause", ""))
                    elif verdict and verdict.result:
                        current = verdict.result
                else:
                    text = self._inspect(design, current, call.name, call.arguments)
                step = Step(call.name, str(call.arguments)[:1500], text[:1500], time.perf_counter() - started)
                self._log(outcome, step, reply if i == 0 else None)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": text})
                if outcome.fixed:
                    outcome.reason = "verified"
                    return outcome
            if outcome.patches >= self.max_patches:
                break
        outcome.reason = "no verified patch within the budget"
        return outcome

    def _request(self, rejected: int) -> dict[str, Any]:
        """Most bugs need little reasoning, so the first attempt is quick. Every rejected patch makes the model think longer."""
        if not self.efforts:
            return self.options
        effort = self.efforts[min(rejected, len(self.efforts) - 1)]
        return {**self.options, "chat_template_kwargs": {**self.options.get("chat_template_kwargs", {}), "reasoning_effort": effort}}

    def _briefing(self, design: Design, failing: SimResult) -> str:
        failure = trace.report(design, failing) if self.use_trace else "\n".join(failing.log.splitlines()[:6])
        return (
            f"# Specification\n{design.spec}\n# RTL of {design.name}\n{trace.numbered(design.rtl)}\n\n"
            f"# Failing simulation\n{failure}\n"
        )

    def _try(self, design: Design, reference: str, arguments: dict[str, Any]) -> tuple[str, Verdict | None]:
        try:
            patched = design.with_rtl(apply_edits(design.rtl, arguments.get("edits") or []))
        except PatchError as error:
            return f"Rejected: {error}.", None
        verdict = verify(patched, reference, self.seeds)
        if verdict.accepted:
            return "Accepted: all checks pass.", verdict
        if verdict.stage == "simulation" and verdict.result:
            detail = trace.report(patched, verdict.result, window=4, max_signals=12).split("\nStatements that drive")[0]
            return (
                "Rejected by the simulation. Your edit was undone, so line numbers still refer to the original listing.\n"
                f"With your edit:\n{detail}\nThink again about the root cause.",
                verdict,
            )
        return f"Rejected at {verdict.stage}: {verdict.message}. Your edit was undone.", verdict

    def _inspect(self, design: Design, current: SimResult, name: str, arguments: dict[str, Any]) -> str:
        try:
            if name == "show_wave" and current.wave:
                first = int(arguments["first_cycle"])
                last = min(int(arguments["last_cycle"]), first + 23)
                return wv.table(current.wave, [str(s) for s in arguments["signals"]][:16], first, last)
            if name == "trace_signal":
                cone = trace.cone(design, str(arguments["signal"]))
                signals = ", ".join(f"{n} ({e} clock{'s' if e != 1 else ''} earlier)" if e else n for n, e in cone.signals)
                return f"Signals: {signals}\n{trace.numbered(design.rtl, cone.lines)}"
            if name == "search_docs" and self.search:
                return self.search(str(arguments["query"]))
        except (KeyError, TypeError, ValueError) as error:
            return f"Invalid arguments: {error!r}"
        return f"Unknown tool {name}."

    def _log(self, outcome: Outcome, step: Step, reply: Reply | None) -> None:
        if reply:
            step.prompt_tokens, step.completion_tokens = reply.prompt_tokens, reply.completion_tokens
            step.seconds += reply.seconds
        outcome.steps.append(step)
        if self.on_step:
            self.on_step(step)
