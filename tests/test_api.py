"""Tests of the REST API and the MCP server, with the real EDA tools and a scripted model."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from slackline import evals, flow, tools
from slackline.rtl import load
from slackline.sched import Scheduler, Worker
from slackline.store import Store

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from slackline.api import create_app  # noqa: E402

from .test_tools import ScriptedModel, _line  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "designs" / "bench"
pytestmark = pytest.mark.skipif(
    not (tools.available("iverilog") and tools.available("yosys") and (ROOT / "pdk" / "asap7_rvt_tt.lib").exists()),
    reason="EDA tools or cell library not installed",
)


@pytest.fixture
def client(tmp_path):
    store = Store(f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    task = next(t for t in evals.load_bugs(BENCH) if t["id"] == "sync_fifo-h2")
    broken = load(BENCH / "sync_fifo").with_rtl(evals.broken_rtl(load(BENCH / "sync_fifo"), task))
    n = _line(broken, "assign do_push")
    edit = {"first_line": n, "last_line": n, "code": "assign do_push = push && !full;"}
    fix = {"root_cause": "A push was accepted while full.", "edits": [edit]}
    with TestClient(create_app(ROOT, store, ScriptedModel(("search_docs", {"query": "push while full"}), ("propose_fix", fix)))) as c:
        c.store = store
        yield c
    store.close()


def test_designs_and_failure_view(client):
    designs = {d["name"]: d for d in client.get("/api/designs").json()}
    assert designs["sync_fifo"]["assertions"] >= 5 and "sync_fifo-h2" in designs["sync_fifo"]["bugs"]
    failure = client.get("/api/bugs/sync_fifo-h2").json()
    assert failure["status"] == "fail" and failure["cycle"] in failure["cycles"]
    wave = {w["name"]: w for w in failure["waves"]}
    index = failure["cycles"].index(failure["cycle"])
    signal = failure["signals"][0]
    assert wave[signal]["values"][index] != wave[f"{signal}_expected"]["values"][index]
    assert client.get("/api/bugs/nope").status_code == 404 and client.get("/api/designs/nope").status_code == 404


def test_debug_session_ends_with_a_verified_patch_that_is_remembered(client):
    failure = client.get("/api/bugs/sync_fifo-h2").json()
    session = client.post("/api/sessions", json={"design": "sync_fifo", "rtl": failure["rtl"]}).json()["session"]
    deadline = time.time() + 120
    while (state := client.get(f"/api/sessions/{session}").json())["state"] == "running" and time.time() < deadline:
        time.sleep(0.3)
    assert state["state"] == "fixed" and [s["action"] for s in state["steps"]] == ["search_docs", "propose_fix"]
    assert "Storage and pointers" in state["steps"][0]["result"]
    assert "-  assign do_push      = push && (!full || pop);" in state["patch"] and "+  assign do_push = push && !full;" in state["patch"]
    hits = client.get("/api/search", params={"q": "push accepted while full", "limit": 3}).json()
    assert "fixes" in [h["source"] for h in hits]


def test_regression_from_the_api_is_worked_off_and_explained(client):
    run = client.post("/api/runs", json={"designs": ["rr_arbiter"], "seeds": 2, "revision": "abc"}).json()["run"]
    Worker(Scheduler(client.store), flow.STEPS, slots=3).run(drain=True)
    detail = client.get(f"/api/runs/{run}").json()
    assert detail["states"] == {"done": 5} and detail["bottlenecks"]["critical_path"][0]["job"] == "rr_arbiter/lint"
    assert client.get("/api/runs").json()[0]["passed"] == 5 and client.get("/api/ppa").json()["rr_arbiter"][0]["area_um2"] > 0
    assert 'slackline_jobs_total{outcome="passed",step="sim"}' in client.get("/metrics").text


def test_bad_requests_are_refused(client):
    assert client.post("/api/runs", json={"seeds": 0}).status_code == 422
    assert client.post("/api/runs", json={"designs": ["nope"]}).status_code == 404
    assert client.post("/api/ideas", json={"design": "add32", "rtl": "x", "goal": "beauty"}).status_code == 422
    broken = client.post("/api/simulate", json={"design": "sync_fifo", "rtl": "module sync_fifo; garbage"})
    assert broken.json()["status"] == "compile_error"


def test_dashboard_is_served(client):
    assert "Slackline" in client.get("/").text and "waveform" in client.get("/charts.js").text


def test_mcp_tools_support_a_debug_session():
    anyio = pytest.importorskip("anyio")
    from mcp import Client

    from slackline.mcp_server import build

    broken = load(BENCH / "sync_fifo").rtl.replace("(count == DEPTH)", "(count == DEPTH - 4'd1)")

    async def session() -> None:
        async with Client(build(ROOT)) as mcp:
            names = {t.name for t in (await mcp.list_tools()).tools}
            assert {"simulate", "trace_signal", "search_docs", "prove_equivalent", "measure_ppa", "try_idea"} <= names

            async def call(name, **arguments):
                result = await mcp.call_tool(name, arguments)
                return " ".join(c.text for c in result.content if hasattr(c, "text"))

            assert "full: expected 0x0, got 0x1" in await call("simulate", design="sync_fifo", rtl_text=broken)
            assert "Flags" in await call("search_docs", query="when is the full flag high")
            assert (await call("prove_equivalent", design="sync_fifo", rtl_text=broken)).startswith("refuted")
            assert json.loads(await call("measure_ppa", design="lzc32"))["area_um2"] > 0

    anyio.run(session)
