"""REST API and dashboard server.

    slackline serve --db postgresql://... --port 8000

The dashboard in web/ uses only this API. Agent sessions run in the background and can be followed step by step.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import evals, flow, formal, ideas, ppa, rtl, sim, telemetry, trace
from .agent import DebugAgent, Step
from .knowledge import Knowledge, index_project
from .llm import ChatModel, ModelError, OpenAIModel
from .rtl import Design
from .sched import Scheduler
from .store import Store, now

MAX_RTL = 200_000


class RegressionRequest(BaseModel):
    designs: list[str] = Field(default_factory=list, description="Empty for all designs")
    seeds: int = Field(5, ge=1, le=200)
    revision: str = ""


class RtlRequest(BaseModel):
    design: str
    rtl: str = Field(max_length=MAX_RTL)


class IdeaRequest(RtlRequest):
    goal: str = Field("delay", pattern="^(delay|area)$")
    text: str = ""


def create_app(root: Path, store: Store, model: ChatModel | None = None) -> FastAPI:
    app = FastAPI(title="Slackline", version="1.0", description="RTL debug, regression and PPA for engineers and agents")
    bench = root / "designs" / "bench"
    designs = {d.name: d for group in ("bench", "ppa") for d in rtl.load_all(root / "designs" / group)}
    tasks = {t["id"]: t for t in evals.load_bugs(bench)}
    scheduler = Scheduler(store)
    knowledge = Knowledge(store)
    index_project(knowledge, list(designs.values()), root / "docs")
    chat = model or OpenAIModel()
    options = json.loads(os.environ.get("SLACKLINE_LLM_OPTIONS", "{}"))

    def pick(name: str) -> Design:
        if name not in designs:
            raise HTTPException(404, f"unknown design {name}")
        return designs[name]

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "database": "postgresql" if store.postgres else "sqlite", "queued": scheduler.pending()}

    @app.get("/api/designs")
    def list_designs() -> list[dict[str, Any]]:
        bugs: dict[str, list[str]] = defaultdict(list)
        for task in tasks.values():
            bugs[task["design"]].append(task["id"])
        return [
            {"name": d.name, "title": (d.spec or d.rtl).splitlines()[0].lstrip("#/ "), "lines": len(d.rtl.splitlines()),
             "assertions": d.props.count("assert ("), "bugs": bugs.get(d.name, [])} for d in designs.values()
        ]  # fmt: skip

    @app.get("/api/designs/{name}")
    def design_detail(name: str) -> dict[str, str]:
        d = pick(name)
        return {"name": d.name, "spec": d.spec, "rtl": d.rtl, "props": d.props}

    # --- Regressions ---

    @app.post("/api/runs", status_code=202)
    def start_run(request: RegressionRequest) -> dict[str, str]:
        chosen = [pick(n) for n in request.designs] or [d for d in designs.values() if d.spec]
        jobs = flow.regression(store, chosen, request.seeds)
        return {"run": scheduler.submit("regression", jobs, flow.versions, request.revision)}

    @app.get("/api/runs")
    def list_runs(limit: int = 30) -> list[dict[str, Any]]:
        rows = store.rows(
            "SELECT r.id, r.name, r.revision, r.created, COUNT(*) AS jobs, SUM(j.cached) AS cached,"
            " SUM(CASE WHEN j.state = 'done' THEN 1 ELSE 0 END) AS passed,"
            " SUM(CASE WHEN j.state = 'failed' THEN 1 ELSE 0 END) AS failed,"
            " SUM(CASE WHEN j.state IN ('waiting', 'ready', 'running') THEN 1 ELSE 0 END) AS open, MAX(j.finished) AS finished"
            " FROM runs r JOIN jobs j ON j.run_id = r.id GROUP BY r.id, r.name, r.revision, r.created ORDER BY r.created DESC LIMIT ?",
            (min(limit, 200),),
        )
        return [{**r, "seconds": round((r["finished"] or r["created"]) - r["created"], 2)} for r in rows]

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: str) -> dict[str, Any]:
        if not store.one("SELECT id FROM runs WHERE id = ?", (run_id,)):
            raise HTTPException(404, "unknown run")
        jobs = store.rows(
            "SELECT name, step, design, state, attempt, worker, cached, created, ready, started, finished, result"
            " FROM jobs WHERE run_id = ? ORDER BY created", (run_id,)
        )  # fmt: skip
        return {**flow.summary(store, run_id), "bottlenecks": flow.bottlenecks(store, run_id), "items": jobs}

    @app.get("/api/ppa")
    def ppa_history() -> dict[str, list[dict[str, Any]]]:
        """PPA of every design over time, one point for each run."""
        rows = store.rows(
            "SELECT j.design, j.result, r.created, r.revision FROM jobs j JOIN runs r ON r.id = j.run_id"
            " WHERE j.step = 'ppa' AND j.state = 'done' ORDER BY r.created"
        )
        history: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            history[r["design"]].append({"created": r["created"], "revision": r["revision"], **json.loads(r["result"])})
        return history

    # --- Debug ---

    @app.get("/api/bugs/{bug_id}")
    def failure(bug_id: str) -> dict[str, Any]:
        """A benchmark failure with everything the waveform viewer shows."""
        if bug_id not in tasks:
            raise HTTPException(404, "unknown bug")
        design = pick(tasks[bug_id]["design"])
        return _failure(design, design.with_rtl(evals.broken_rtl(design, tasks[bug_id])))

    @app.post("/api/simulate")
    def simulate(request: RtlRequest) -> dict[str, Any]:
        design = pick(request.design)
        return _failure(design, design.with_rtl(request.rtl))

    @app.post("/api/sessions", status_code=202)
    def start_session(request: RtlRequest) -> dict[str, str]:
        design = pick(request.design)
        broken = design.with_rtl(request.rtl)
        session = uuid.uuid4().hex[:12]
        store.run(
            "INSERT INTO sessions (id, design, model, state, created, steps) VALUES (?, ?, ?, 'running', ?, '[]')",
            (session, design.name, chat.name, now()),
        )
        threading.Thread(target=_debug, args=(session, design, broken), daemon=True).start()
        return {"session": session}

    @app.get("/api/sessions")
    def list_sessions() -> list[dict[str, Any]]:
        rows = store.rows("SELECT * FROM sessions ORDER BY created DESC LIMIT 50")
        return [{**r, "steps": len(json.loads(r["steps"]))} for r in rows]

    @app.get("/api/sessions/{session}")
    def session_detail(session: str) -> dict[str, Any]:
        row = store.one("SELECT * FROM sessions WHERE id = ?", (session,))
        if not row:
            raise HTTPException(404, "unknown session")
        return {**row, "steps": json.loads(row["steps"])}

    def _debug(session: str, design: Design, broken: Design) -> None:
        steps: list[dict[str, Any]] = []

        def record(step: Step) -> None:
            steps.append(asdict(step))
            telemetry.model_used(chat.name, step.prompt_tokens, step.completion_tokens)
            store.run("UPDATE sessions SET steps = ? WHERE id = ?", (json.dumps(steps), session))

        state, cause, patch = "failed", "", ""
        try:
            with telemetry.span("debug session", design=design.name, session=session):
                agent = DebugAgent(chat, knowledge.as_text, options=options, efforts=evals.MODES["agent"]["efforts"], on_step=record)
                outcome = agent.run(broken, design.rtl)
            state, cause = ("fixed", outcome.root_cause) if outcome.fixed else ("open", outcome.reason)
            telemetry.patch_checked(chat.name, "accepted" if outcome.fixed else "rejected")
            if outcome.fixed:
                patch = trace.unified_diff(broken.rtl, outcome.rtl, f"{design.name}.sv")
                before, after = trace.changed_lines(broken.rtl, outcome.rtl)
                signal = sim.regress(broken, design.rtl, range(1, 4)).mismatches[0].signal
                knowledge.remember_fix(design.name, signal, cause, before, after)
        except (ModelError, OSError) as error:
            cause = str(error)[:500]
        store.run(
            "UPDATE sessions SET state = ?, root_cause = ?, patch = ?, finished = ? WHERE id = ?",
            (state, cause, patch, now(), session),
        )
        store.close()

    # --- Design ideas and search ---

    @app.post("/api/ideas")
    def try_idea(request: IdeaRequest) -> dict[str, Any]:
        design = pick(request.design)
        base = ppa.measure(design, signoff=False)
        idea = ideas.evaluate(design, request.rtl, base, base, request.goal, request.text)
        measured = idea.ppa.as_dict() if idea.ppa else None
        return {"status": idea.status, "summary": idea.summary(base), "base": base.as_dict(), "ppa": measured}

    @app.post("/api/equivalence")
    def equivalence(request: RtlRequest) -> dict[str, Any]:
        design = pick(request.design)
        proof = formal.equivalent(design.with_rtl(request.rtl), design.rtl)
        return {"status": proof.status, "seconds": round(proof.seconds, 2)}

    @app.get("/api/search")
    def search(q: str, limit: int = 5) -> list[dict[str, Any]]:
        return [asdict(hit) for hit in knowledge.search(q, min(limit, 20))]

    @app.get("/api/evaluations")
    def evaluations() -> dict[str, Any]:
        """Published benchmark results from results/."""
        found = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((root / "results").glob("*.json"))}
        return {k: {m: v for m, v in d.items() if m != "rows"} if isinstance(d, dict) else d for k, d in found.items()}

    @app.get("/metrics")
    def metrics() -> Response:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    app.mount("/", StaticFiles(directory=root / "web", html=True), name="web")
    return app


def _failure(design: Design, broken: Design) -> dict[str, Any]:
    result = sim.regress(broken, design.rtl, range(1, 4))
    out: dict[str, Any] = {"design": design.name, "status": result.status, "rtl": broken.rtl, "log": result.log[:4000]}
    if result.status != "fail" or not result.wave or not result.mismatches:
        return out
    first = result.mismatches[0].cycle
    wrong = [m.signal for m in result.mismatches if m.cycle == first]
    cone = trace.cone(broken, wrong[0])
    names = [n for w in wrong for n in (f"{w}_expected", w)] + [n for n, _ in cone.signals if n not in wrong]
    cycles = list(range(max(0, first - 12), first + 3))
    waves = []
    for name in names:
        full = result.wave.resolve(name)
        if full:
            waves.append({"name": name, "width": result.wave.widths[full], "values": [result.wave.at(full, c) for c in cycles],
                          "wrong": name in wrong})  # fmt: skip
    return {**out, "cycle": first, "signals": wrong, "cycles": cycles, "waves": waves[:18], "lines": cone.lines}
