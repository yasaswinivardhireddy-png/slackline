"""Tests that need no EDA tools: patches, waveforms, retrieval, scheduling and reports."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

from slackline import evals, flow, wave
from slackline.agent import PatchError, apply_edits
from slackline.knowledge import HashEmbedder, Knowledge, chunks, index_project
from slackline.rtl import load_all, rename_modules
from slackline.sched import Job, Scheduler, Worker
from slackline.store import Store

ROOT = Path(__file__).resolve().parents[1]
RTL = """module m (
  input  logic a,
  output logic y
);
  assign y = a;
  // one
  // two
endmodule
"""


@pytest.fixture
def store(tmp_path):
    """SQLite by default. CI also runs these tests with PostgreSQL."""
    url = os.environ.get("TEST_DATABASE_URL")
    s = Store(url or f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    for table in ("job_needs", "jobs", "results", "runs", "blobs", "sessions", "documents"):
        s.run(f"DELETE FROM {table}")
    yield s
    s.close()


# --- Patches ---


def edit(old: str, new: str) -> list[dict[str, str]]:
    return [{"old": old, "new": new}]


def test_edit_replaces_quoted_lines_and_keeps_the_indentation():
    assert "  assign y = !a;\n" in apply_edits(RTL, edit("assign y = a;", "assign y = !a;"))
    assert apply_edits(RTL, edit("  assign y = a;\n  // one", "  assign y = 0;\n  // extra\n  // 1")).splitlines()[4:8] == [
        "  assign y = 0;", "  // extra", "  // 1", "  // two",
    ]  # fmt: skip


def test_listing_numbers_and_spacing_do_not_matter():
    assert "  assign y = 0;\n" in apply_edits(RTL, edit("  5    assign   y = a;", "  5    assign y = 0;"))


def test_a_unique_part_of_a_line_can_be_replaced_and_lines_can_be_deleted():
    assert "assign y = ~a;" in apply_edits(RTL, edit("= a;", "= ~a;"))
    assert "// two" not in apply_edits(RTL, edit("  // two", ""))


@pytest.mark.parametrize(
    ("edits", "reason"),
    [
        ([], "no edits"),
        (edit("  input  logic a,", "  input  logic b,"), "not in the module body"),  # The header is off limits.
        (edit("assign y = b;", "assign y = 0;"), "not in the module body"),
        (edit("  //", "  // x"), "several times"),
        (edit("", "assign y = 0;"), "old is empty"),
        (edit("assign y = a;", "assign y = a;"), "changes nothing"),
        (edit("assign y = a;", "\n".join(f"wire w{i};" for i in range(20))), "at most 12"),  # A rewrite, not a fix.
        ([{"old": "assign y = a;"}], "old and new"),
        (["assign y = 0;"], "old and new"),
    ],
)
def test_unsafe_or_malformed_edits_are_refused_with_a_reason(edits, reason):
    with pytest.raises(PatchError, match=reason):
        apply_edits(RTL, edits)

# --- Waveforms ---

VCD = """$timescale 1ps $end
$scope module tb $end
$var reg 1 ! clk $end
$scope module dut $end
$var wire 4 " count [3:0] $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
0!
bx "
#5000
1!
b11 "
#15000
b100 "
"""


def test_vcd_values_are_sampled_before_the_clock_edge():
    w = wave.parse_vcd(VCD)
    assert [w.at("dut.count", c) for c in range(3)] == ["xxxx", "0011", "0100"]
    assert w.resolve("count") == "dut.count" and w.at("missing", 0) is None


def test_wave_table_marks_the_failing_cycle():
    text = wave.table(wave.parse_vcd(VCD), ["count", "unknown"], -2, 1, mark=1)
    assert text.splitlines() == ["cycle  0  1*", "count  x   3"]


# --- Retrieval ---


def test_specifications_are_split_by_section():
    parts = chunks("x", "# x: a block\nintro\n## One\nfirst\n\n## Two\nsecond\n")
    assert parts == [("x: a block / One", "first"), ("x: a block / Two", "second")]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("when does the overflow flag of the fifo clear", "sync_fifo: synchronous FIFO / Overflow"),
        ("which requester has the lowest priority", "rr_arbiter: four-way round-robin arbiter / Arbitration order"),
        ("sign extension of a loaded byte", "lsu_align: load/store alignment unit / Loads"),
        ("clamp the partial sum", "mac_pe: systolic-array processing element / Saturation"),
        ("response for a write to the status register", "axil_regs: AXI4-Lite register block / Write response"),
    ],
)
def test_search_finds_the_section_that_answers_a_question(store, query, expected):
    knowledge = Knowledge(store, HashEmbedder())
    index_project(knowledge, load_all(ROOT / "designs" / "bench"))
    assert expected in [h.title for h in knowledge.search(query, limit=3)]


def test_verified_fixes_can_be_found_again(store):
    knowledge = Knowledge(store, HashEmbedder())
    index_project(knowledge, load_all(ROOT / "designs" / "bench"))
    knowledge.remember_fix("sync_fifo", "full", "The full flag compared with depth minus one.", "count == 7", "count == 8")
    assert knowledge.search("full flag rises one entry too early", limit=2)[0].source == "fixes"
    assert knowledge.search("full flag", source="fixes", limit=5)[0].source == "fixes"


def test_an_in_memory_store_is_shared_between_threads():
    store = Store("sqlite:///:memory:")
    sha, seen = store.put_blob("text"), []
    thread = threading.Thread(target=lambda: seen.append(store.blob(sha)))
    thread.start()
    thread.join()
    assert seen == ["text"]


# --- Scheduler ---


def _versions(step: str) -> str:
    return "v1"


def _run(store, jobs, steps, slots=4, lease=5.0):
    scheduler = Scheduler(store, lease)
    run_id = scheduler.submit("test", jobs, _versions)
    Worker(scheduler, steps, slots, name="w").run(drain=True)
    return run_id, {r["name"]: r for r in store.rows("SELECT * FROM jobs WHERE run_id = ?", (run_id,))}


def test_jobs_run_after_everything_they_need(store):
    order: list[str] = []
    lock = threading.Lock()

    def step(payload, blob):
        with lock:
            order.append(payload["n"])
        return True, {}

    jobs = [Job("d", "s", "x", {"n": "d"}, ["b", "c"]), Job("a", "s", "x", {"n": "a"}),
            Job("b", "s", "x", {"n": "b"}, ["a"]), Job("c", "s", "x", {"n": "c"}, ["a"])]  # fmt: skip
    _, rows = _run(store, jobs, {"s": step})
    assert order[0] == "a" and order[-1] == "d" and sorted(order) == list("abcd")
    assert {r["state"] for r in rows.values()} == {"done"}


def test_a_failure_skips_everything_downstream(store):
    jobs = [Job("lint", "bad", "x", {}), Job("sim", "good", "x", {}, ["lint"]), Job("ppa", "good", "x", {}, ["sim"]),
            Job("other", "good", "y", {"y": 1})]  # fmt: skip
    _, rows = _run(store, jobs, {"bad": lambda p, b: (False, {"why": "x"}), "good": lambda p, b: (True, {})})
    assert {n: r["state"] for n, r in rows.items()} == {"lint": "failed", "sim": "skipped", "ppa": "skipped", "other": "done"}


def test_unchanged_work_comes_from_the_cache_and_changed_work_does_not(store):
    calls: list[int] = []

    def step(payload, blob):
        calls.append(payload["n"])
        return True, {"value": payload["n"] * 2}

    _run(store, [Job(f"j{n}", "s", "x", {"n": n}) for n in range(5)], {"s": step})
    _, rows = _run(store, [Job(f"j{n}", "s", "x", {"n": n}) for n in range(6)], {"s": step})
    assert sorted(calls) == [0, 1, 2, 3, 4, 5]
    assert sum(r["cached"] for r in rows.values()) == 5 and json.loads(rows["j3"]["result"]) == {"value": 6}


def test_a_crashing_step_is_retried_and_then_reported(store):
    calls = []

    def step(payload, blob):
        calls.append(1)
        raise OSError("licence server unreachable")

    _, rows = _run(store, [Job("a", "s", "x", {})], {"s": step})
    assert len(calls) == 3 and rows["a"]["state"] == "failed" and "licence server" in rows["a"]["result"]
    assert store.rows("SELECT * FROM results") == []  # An infrastructure error must not be cached.


def test_a_dead_workers_job_moves_on_and_its_late_result_is_refused(store):
    scheduler = Scheduler(store, lease_seconds=0.2)
    scheduler.submit("test", [Job("a", "s", "x", {})], _versions)
    lost = scheduler.claim("dead")
    assert lost and scheduler.claim("other") is None
    time.sleep(0.3)
    assert scheduler.reap() == 1
    taken = scheduler.claim("alive")
    assert taken and taken["attempt"] == 2
    assert not scheduler.renew(lost) and not scheduler.complete(lost, True, {"from": "dead"})
    assert scheduler.complete(taken, True, {"from": "alive"})
    row = store.one("SELECT * FROM jobs")
    assert row and row["state"] == "done" and json.loads(row["result"]) == {"from": "alive"}


def test_a_long_job_keeps_its_lease(store):
    _, rows = _run(store, [Job("a", "s", "x", {})], {"s": lambda p, b: (time.sleep(0.9), (True, {}))[1]}, slots=3, lease=0.3)
    assert rows["a"]["attempt"] == 1 and rows["a"]["state"] == "done"


def test_concurrent_workers_never_share_a_job(store):
    scheduler = Scheduler(store)
    scheduler.submit("test", [Job(f"j{i}", "s", "x", {"i": i}) for i in range(60)], _versions)
    claimed: list[str] = []
    lock = threading.Lock()

    def take(name):
        while job := scheduler.claim(name):
            with lock:
                claimed.append(job["id"])
        store.close()

    threads = [threading.Thread(target=take, args=(f"w{i}",)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(claimed) == 60 == len(set(claimed))


@pytest.mark.parametrize("jobs", [[Job("a", "s", "x", {}, ["b"]), Job("b", "s", "x", {}, ["a"])], [Job("a", "s", "x", {}, ["zzz"])],
                                  [Job("a", "s", "x", {}), Job("a", "s", "x", {})]])  # fmt: skip
def test_impossible_graphs_are_refused(store, jobs):
    with pytest.raises(ValueError):
        Scheduler(store).submit("test", jobs, _versions)
    assert store.rows("SELECT * FROM runs") == []


def test_bottleneck_report_follows_the_critical_path(store):
    slow = {"fast": lambda p, b: (True, {}), "slow": lambda p, b: (time.sleep(0.3), (True, {}))[1]}
    jobs = [Job("a", "fast", "x", {}), Job("b", "slow", "x", {}, ["a"]), Job("c", "fast", "x", {"c": 1}, ["a"]),
            Job("d", "fast", "x", {"d": 1}, ["b", "c"])]  # fmt: skip
    run_id, _ = _run(store, jobs, slow)
    report = flow.bottlenecks(store, run_id)
    assert [j["job"] for j in report["critical_path"]] == ["a", "b", "d"]
    # The same when the last two jobs finish in one tick of the clock.
    ended = store.one("SELECT MAX(finished) AS t FROM jobs")["t"]
    store.run("UPDATE jobs SET finished = ? WHERE name IN ('b', 'd')", (ended,))
    assert [j["job"] for j in flow.bottlenecks(store, run_id)["critical_path"]] == ["a", "b", "d"]
    assert report["steps"][0]["step"] == "slow" and "longest job is b " in report["advice"]


# --- Benchmark ---


def test_every_benchmark_bug_applies_to_the_current_designs():
    designs = evals.bench_designs(ROOT / "designs" / "bench")
    tasks = evals.load_bugs(ROOT / "designs" / "bench")
    assert len(tasks) == len({t["id"] for t in tasks}) == 94
    for task in tasks:
        assert evals.broken_rtl(designs[task["design"]], task) != designs[task["design"]].rtl


def test_shards_cover_every_task_once():
    assert sorted(x for i in range(1, 8) for x in evals.shard(list(range(94)), f"{i}/7")) == list(range(94))


def test_module_is_taken_out_of_a_chatty_answer():
    text = "Sure:\n```verilog\nmodule TopModule(input a);\nendmodule\n```\nHope it helps with the module."
    assert evals.module_from(text) == "module TopModule(input a);\nendmodule\n"


def test_renaming_covers_instances_and_leaves_other_names_alone():
    text = "module top; sub u_sub(); endmodule\nmodule sub; wire sub_x; endmodule"
    assert rename_modules(text, "__ref") == "module top__ref; sub__ref u_sub(); endmodule\nmodule sub__ref; wire sub_x; endmodule"
