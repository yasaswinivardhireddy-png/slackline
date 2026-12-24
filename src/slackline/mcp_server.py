"""MCP server: gives any AI assistant (VS Code, Claude, Cursor) the same tools that the debug agent has.

    slackline mcp

RTL is passed as text and every tool is read-only, so an assistant cannot change a file through this server.
"""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import formal, ideas, ppa, rtl, sim, trace
from . import wave as wv
from .knowledge import Knowledge, index_project
from .rtl import Design
from .store import Store

INSTRUCTIONS = """Tools for RTL debug and design. Typical debug session: simulate the block, read the failure report, look at
more signals with show_wave or trace_signal, search the specification, then check the edited RTL with simulate and
prove_equivalent. For power, performance and area use measure_ppa and try_idea; an idea only counts when it is proven."""


def build(root: Path, store: Store | None = None) -> MCPServer:
    server: MCPServer = MCPServer("slackline", instructions=INSTRUCTIONS)
    designs = {d.name: d for group in ("bench", "ppa") for d in rtl.load_all(root / "designs" / group)}
    knowledge = Knowledge(store or Store("sqlite:///:memory:"))
    index_project(knowledge, list(designs.values()), root / "docs")

    def pick(design: str, rtl_text: str) -> Design:
        if design not in designs:
            raise ValueError(f"unknown design {design}; known: {', '.join(sorted(designs))}")
        return designs[design].with_rtl(rtl_text) if rtl_text else designs[design]

    @server.tool()
    def list_designs() -> dict[str, str]:
        """List all blocks with the first line of their specification."""
        return {d.name: (d.spec or d.rtl).splitlines()[0].lstrip("#/ ") for d in designs.values()}

    @server.tool()
    def read_design(design: str) -> str:
        """Read the specification and the RTL of a block, with line numbers."""
        d = pick(design, "")
        return f"{d.spec}\n{trace.numbered(d.rtl)}"

    @server.tool()
    def simulate(design: str, rtl_text: str, seeds: int = 3) -> str:
        """Simulate changed RTL against the reference model. A failure comes with a waveform and a driver trace."""
        d = pick(design, rtl_text)
        result = sim.regress(d, designs[design].rtl, range(1, min(seeds, 20) + 1))
        return "PASS" if result.passed else trace.report(d, result)

    @server.tool()
    def show_wave(design: str, rtl_text: str, signals: list[str], first_cycle: int, last_cycle: int, seed: int = 1) -> str:
        """Show signal values over a range of cycles (at most 24)."""
        result = sim.simulate(pick(design, rtl_text), designs[design].rtl, seed=seed)
        if result.wave is None:
            return result.log
        return wv.table(result.wave, signals[:20], first_cycle, min(last_cycle, first_cycle + 23))

    @server.tool()
    def trace_signal(design: str, signal: str, rtl_text: str = "") -> str:
        """List the signals and statements that drive a signal, through up to two registers."""
        d = pick(design, rtl_text)
        cone = trace.cone(d, signal)
        return ", ".join(n for n, _ in cone.signals) + "\n" + trace.numbered(d.rtl, cone.lines)

    @server.tool()
    def search_docs(query: str, limit: int = 4) -> str:
        """Search specifications, coding guidelines and earlier fixes."""
        return knowledge.as_text(query, min(limit, 10))

    @server.tool()
    def prove_equivalent(design: str, rtl_text: str) -> str:
        """Prove that changed RTL behaves exactly like the original block, or find a counterexample."""
        proof = formal.equivalent(pick(design, rtl_text), designs[design].rtl)
        return f"{proof.status} after {proof.seconds:.1f} s"

    @server.tool()
    def measure_ppa(design: str, rtl_text: str = "") -> dict[str, float | int | str]:
        """Synthesize a block on the 7 nm library and measure area and critical path."""
        return ppa.measure(pick(design, rtl_text), signoff=False).as_dict()

    @server.tool()
    def try_idea(design: str, rtl_text: str, goal: str = "delay") -> str:
        """Check a rewrite: it must be proven equivalent and improve the goal, 'delay' or 'area'."""
        if goal not in ideas.LIMITS:
            raise ValueError("goal must be delay or area")
        original = designs[design]
        base = ppa.measure(original, signoff=False)
        return ideas.evaluate(original, rtl_text, base, base, goal).summary(base)

    return server
