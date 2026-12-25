"""Tests with the real EDA tools. They are skipped where the tools are not installed."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from slackline import evals, flow, formal, ideas, ppa, sim, tools, trace
from slackline.agent import DebugAgent, verify
from slackline.llm import ModelError, Reply, ToolCall
from slackline.rtl import Design, load, load_all
from slackline.sched import Scheduler, Worker
from slackline.store import Store

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "designs" / "bench"
DESIGNS = load_all(BENCH)
needs_tools = pytest.mark.skipif(not (tools.available("iverilog") and tools.available("yosys")), reason="EDA tools not installed")
needs_pdk = pytest.mark.skipif(not (ROOT / "pdk" / "asap7_rvt_tt.lib").exists(), reason="cell library not downloaded")
pytestmark = needs_tools


def fifo(find: str = "", replace: str = "") -> Design:
    design = load(BENCH / "sync_fifo")
    assert find in design.rtl
    return design.with_rtl(design.rtl.replace(find, replace)) if find else design


@pytest.mark.parametrize("design", DESIGNS, ids=lambda d: d.name)
def test_every_design_passes_its_own_checks(design):
    assert sim.simulate(design, design.rtl, cycles=1500, wave=False).passed
    proof = formal.check_properties(design)
    assert proof is None or proof.holds, proof


def test_failure_report_leads_to_the_bug():
    broken = fifo("(count == DEPTH)", "(count == DEPTH - 4'd1)")
    result = sim.simulate(broken, fifo().rtl)
    text = trace.report(broken, result)
    assert result.status == "fail" and result.mismatches[0].signal == "full"
    assert "assign full         = (count == DEPTH - 4'd1);" in text and "full_expected" in text
    assert "mem[wptr] <= din" not in text  # The data path cannot influence the flag.


def test_trace_crosses_registers_and_memories():
    signals = dict(trace.cone(fifo(), "dout").signals)
    assert signals["dout"] == 0 and signals["rptr"] == 0 and signals["do_pop"] == 1 and "mem" in signals


def test_trace_shows_the_constants_that_the_logic_uses():
    design = load(BENCH / "rv_alu")
    shown = trace.numbered(design.rtl, trace.cone(design, "y").lines)
    assert "XOR = 4'd5" in shown and "(a) >>> shamt" in shown and ");" not in shown.splitlines()


def test_later_attempts_think_longer():
    agent = DebugAgent(ScriptedModel(), options={"max_tokens": 5}, efforts=("low", "high"))
    asked = [agent._request(n)["chat_template_kwargs"]["reasoning_effort"] for n in range(3)]
    assert asked == ["low", "high", "high"] and agent._request(0)["max_tokens"] == 5


def test_reference_internals_are_not_in_the_waveform():
    wave = sim.simulate(fifo("push && !full;", "push;"), fifo().rtl).wave
    assert wave and "dut.count" in wave.changes and not [n for n in wave.changes if n.startswith("ref_model")]


def test_broken_syntax_and_endless_simulations_are_reported_as_such():
    assert sim.simulate(fifo("assign full", "assgn full"), fifo().rtl).status == "compile_error"


def test_equivalence_accepts_a_rewrite_and_refutes_a_bug():
    rewrite = fifo("(count == 4'd0)", "!(|count)")
    assert formal.equivalent(rewrite, fifo().rtl).status == "proven"
    # Only wrong when the FIFO is full and both sides move, which random tests can miss for a long time.
    assert formal.equivalent(fifo("push && !full;", "push && (!full || pop);"), fifo().rtl).status == "refuted"


def test_assertions_catch_a_bug_without_a_reference_model():
    design = fifo("if (do_push && !do_pop) ", "if (do_push) ")
    if not design.props:
        pytest.skip("no properties")
    proof = formal.check_properties(design)
    assert proof and proof.status == "refuted"


class ScriptedModel:
    """Plays back tool calls, so that the agent loop can be tested without a model."""

    name = "scripted"

    def __init__(self, *calls: tuple[str, dict[str, Any]]) -> None:
        self.calls = list(calls)
        self.seen: list[str] = []

    def chat(self, messages, tools=None, **options):
        self.seen.append(str(messages[-1]["content"]))
        name, arguments = self.calls.pop(0)
        return Reply("", [ToolCall("1", name, arguments)] if name else [], 10, 5)


def propose(cause: str, old: str, new: str) -> tuple[str, dict[str, Any]]:
    return "propose_fix", {"root_cause": cause, "edits": [{"old": old, "new": new}]}


def test_agent_uses_feedback_and_stops_at_a_verified_patch():
    broken = fifo("(count == DEPTH)", "(count == DEPTH - 4'd1)")
    wrong = "(count == DEPTH - 4'd1)"
    model = ScriptedModel(
        ("show_wave", {"signals": ["count", "full"], "first_cycle": 0, "last_cycle": 5}),
        propose("typo", wrong, "(cuont == DEPTH)"),  # Does not compile, so it does not count as an attempt.
        propose("guess", wrong, "(count == 4'd6)"),
        propose("off by one", wrong, "(count == DEPTH)"),
    )
    outcome = DebugAgent(model).run(broken, fifo().rtl)
    assert outcome.fixed and outcome.patches == 2 and outcome.root_cause == "off by one"
    assert "count" in model.seen[1] and model.seen[2].startswith("Rejected at lint")
    assert model.seen[3].startswith("Rejected by the simulation") and "+  assign full         = (count == 4'd6);" in model.seen[3]
    assert formal.equivalent(fifo().with_rtl(outcome.rtl), fifo().rtl).status == "proven"


def test_a_model_error_ends_one_session_and_not_the_benchmark():
    class Broken(ScriptedModel):
        def chat(self, messages, tools=None, **options):
            raise ModelError("no answer within 5 s")

    broken = fifo("(count == DEPTH)", "(count == DEPTH - 4'd1)")
    outcome = DebugAgent(Broken()).run(broken, fifo().rtl)
    assert not outcome.fixed and outcome.reason.startswith("model error") and outcome.rtl == broken.rtl
    task = next(t for t in evals.load_bugs(BENCH) if t["design"] == "sync_fifo")
    assert evals.debug_task(Broken(), fifo(), task, "agent", {})["correct"] is False


def test_agent_gives_up_within_its_budget():
    broken = fifo("(count == DEPTH)", "(count == DEPTH - 4'd1)")
    bad = propose("?", "(count == DEPTH - 4'd1)", "1'b0")
    outcome = DebugAgent(ScriptedModel(bad, ("", {}), bad), max_patches=2).run(broken, fifo().rtl)
    assert not outcome.fixed and outcome.rtl == broken.rtl and outcome.patches == 2


def test_special_casing_the_failure_does_not_pass_the_gates():
    """The patch forces the expected value in the failing situation only. Other seeds expose it."""
    broken = fifo("(count == DEPTH)", "(count == DEPTH - 4'd1)")
    cheat = broken.with_rtl(broken.rtl.replace("(count == DEPTH - 4'd1)", "(count == DEPTH - 4'd1) && !(push && !pop && wptr == 3'd5)"))
    assert not verify(cheat, fifo().rtl, range(1, 4)).accepted


def test_a_patch_that_only_satisfies_the_quick_seeds_is_rejected():
    """Entry 3 is never the oldest while the other three are busy, which three short seeds do not show."""
    design = load(BENCH / "tlb4")
    almost = design.with_rtl(design.rtl.replace("{1'b1, plru[2]}", "{1'b1, 1'b0}"))
    seeds = next(range(1, n) for n in range(2, 12) if not sim.regress(almost, design.rtl, range(n - 1, n)).passed)
    quick = range(1, max(2, seeds.stop - 1))
    if not sim.regress(almost, design.rtl, quick).passed:
        pytest.skip("the first seed already finds this bug")
    assert not verify(almost, design.rtl, quick).accepted


def test_a_contradiction_is_never_a_proof():
    """Two drivers of one signal. Without the structural check, the induction engine calls this wrong picker proven."""
    design = load(ROOT / "designs" / "ppa" / "rr_pick16")
    for other in ("16'd1", "req", "grant ^ req"):  # A constant, an input and a combinational loop.
        wrong = design.rtl.replace("endmodule", f"  assign grant = {other};\nendmodule")
        assert formal.equivalent(design.with_rtl(wrong), design.rtl).status == "invalid", other
    counter = load(BENCH / "credit_tx")
    doubled = counter.rtl.replace("  assign send ", "  always_ff @(posedge clk) credit_error <= 1'b1;\n  assign send ")
    assert not verify(counter.with_rtl(doubled), counter.rtl, range(1, 2)).accepted


def test_model_never_sees_the_reference_source():
    task = next(t for t in evals.load_bugs(BENCH) if t["design"] == "rv_alu")
    design = load(BENCH / "rv_alu")
    model = ScriptedModel(("", {}))
    DebugAgent(model, max_turns=1).run(design.with_rtl(evals.broken_rtl(design, task)), design.rtl)
    assert task["wrong"] in model.seen[0] and task["correct"] not in model.seen[0]


@needs_pdk
def test_a_better_adder_tree_is_accepted_and_a_wrong_one_is_not():
    design = load(ROOT / "designs" / "ppa" / "popcount32")
    header = design.rtl[design.rtl.index("module") : design.rtl.index("always_comb")]
    tree = header + """
  logic [31:0] s1, s2, s3, s4;
  assign s1 = (a & 32'h55555555) + ((a >> 1) & 32'h55555555);
  assign s2 = (s1 & 32'h33333333) + ((s1 >> 2) & 32'h33333333);
  assign s3 = (s2 + (s2 >> 4)) & 32'h0F0F0F0F;
  assign s4 = s3 + (s3 >> 8);
  assign count = s4[5:0] + s4[21:16];
endmodule
"""
    base = ppa.measure(design, signoff=False)
    good = ideas.evaluate(design, tree, base, base, "delay")
    assert good.status == "improved" and good.ppa and good.ppa.delay_ps < 0.8 * base.delay_ps
    assert ideas.evaluate(design, tree.replace("s4[21:16]", "6'd0"), base, base, "delay").status == "not equivalent"


@needs_pdk
def test_ideas_may_use_all_of_systemverilog():
    """Functions with control flow and arrays, which the built-in parser of Yosys refuses."""
    design = load(ROOT / "designs" / "ppa" / "max8")
    header = design.rtl[design.rtl.index("module") : design.rtl.index("always_comb")]
    tree = header + """
  typedef struct packed {logic [2:0] index; logic [7:0] value;} item_t;
  function automatic item_t larger(input item_t p, input item_t q);
    return (q.value > p.value) ? q : p;
  endfunction
  item_t [7:0] leaf;
  always_comb begin
    for (int i = 0; i < 8; i++) leaf[i] = '{index: i[2:0], value: values[8*i +: 8]};
    {max_index, max_value} = larger(larger(larger(leaf[0], leaf[1]), larger(leaf[2], leaf[3])),
                                    larger(larger(leaf[4], leaf[5]), larger(leaf[6], leaf[7])));
  end
endmodule
"""
    base = ppa.measure(design, signoff=False)
    good = ideas.evaluate(design, tree, base, base, "delay")
    assert good.status == "improved" and good.ppa and good.ppa.delay_ps < 0.6 * base.delay_ps
    assert ideas.evaluate(design, tree.replace("q.value > p.value", "q.value >= p.value"), base, base, "delay").status == "not equivalent"


@needs_pdk
def test_ppa_is_reproducible():
    design = load(BENCH / "rr_arbiter")
    assert ppa.measure(design, signoff=False) == ppa.measure(design, signoff=False)


@needs_pdk
def test_regression_reruns_only_what_changed(tmp_path):
    store = Store(f"sqlite:///{(tmp_path / 'r.db').as_posix()}")
    scheduler = Scheduler(store)
    designs = [load(BENCH / n) for n in ("rr_arbiter", "credit_tx")]

    def regress(items):
        run = scheduler.submit("nightly", flow.regression(store, items, seeds=2, cycles=300, reference=golden), flow.versions)
        Worker(scheduler, flow.STEPS, slots=4).run(drain=True)
        return flow.summary(store, run)

    golden = {d.name: d.rtl for d in designs}
    first = regress(designs)
    assert first["states"] == {"done": first["jobs"]} and first["cached"] == 0 and set(first["ppa"]) == set(golden)
    broken = designs[1].with_rtl(designs[1].rtl.replace("credits - 3'd1", "credits - 3'd2"))
    second = regress([designs[0], broken])
    assert second["cached"] == first["jobs"] // 2  # The other block did not change.
    assert {f["job"].split("/")[0] for f in second["failures"]} == {"credit_tx"} and "credit_tx" not in second["ppa"]
    store.close()


def test_benchmark_summary_counts_wrong_patches_separately():
    row = {"suite": "debug", "model": "m", "mode": "agent", "kind": "slice", "completion_tokens": 10, "seconds": 1.0, "patches": 1}
    good = {"accepted": True, "correct": True, "note": "equivalence proven"}
    bad = {"accepted": True, "correct": False, "note": "wrong"}
    rows = [row | good, row | bad, row | {"accepted": False, "correct": False, "note": ""}]
    entry = evals.summarize(json.loads(json.dumps(rows)))["debug"]["m"]["agent"]
    assert (entry["fixed"], entry["accepted_but_wrong"], entry["proven_equivalent"]) == (1, 1, 1)


def test_a_crash_of_the_synthesis_tool_is_not_blamed_on_the_design(monkeypatch: pytest.MonkeyPatch):
    design = load(ROOT / "designs" / "ppa" / "add32")
    real = tools.run
    for output, error in (
        ("2.24. Re-integrating ABC results.", tools.ToolError),
        ("ERROR: Can't open ABC output file `/tmp/yosys-abc-x/output.blif'.", tools.ToolError),
        ("rtl.sv:7: ERROR: Module `x' is not part of the design.", ppa.SynthesisError),
    ):
        crash = tools.ToolResult(1, output, 0.1)
        monkeypatch.setattr(tools, "run", lambda cmd, *a, crash=crash: crash if "write_verilog" in cmd[-1] else real(cmd, *a))
        with pytest.raises(error):
            ppa.measure(design, signoff=False)


def test_every_tool_run_has_its_own_temporary_folder(tmp_path: Path):
    shown = tools.run([sys.executable, "-c", "import tempfile; print(tempfile.gettempdir())"], tmp_path)
    assert Path(shown.output.strip()).resolve() == tmp_path.resolve()


def test_an_answer_without_a_module_says_so():
    design = load(ROOT / "designs" / "ppa" / "max8")
    base = ppa.measure(design, signoff=False)
    idea = ideas.evaluate(design, "We need a tree of comparators, so first", base, base, "delay")
    assert idea.status == "invalid" and "no complete module" in idea.detail


def test_verilog_eval_checks_its_own_reference_first(tmp_path: Path):
    """The testbench uses a signal before its declaration, as those of the benchmark do."""
    port = "input a, input b, output y"
    tb = """module tb;
  reg a = 0, b = 0; wire y_ref, y_dut; integer i, errors = 0;
  initial $dumpvars(1, mismatch);
  wire mismatch = y_ref !== y_dut;
  RefModule good (.a(a), .b(b), .y(y_ref)); TopModule dut (.a(a), .b(b), .y(y_dut));
  initial begin
    for (i = 0; i < 4; i = i + 1) begin {a, b} = i; #5; if (mismatch) errors = errors + 1; end
    $display("Mismatches: %0d in 4 samples", errors); $finish;
  end
endmodule
"""
    good, broken = f"module RefModule({port}); assign y = a & b; endmodule\n", "module RefModule(input a); endmodule\n"
    for name, reference in (("good", good), ("broken", broken)):
        (tmp_path / f"{name}_prompt.txt").write_text("Write an AND gate.")
        (tmp_path / f"{name}_ref.sv").write_text(reference)
        (tmp_path / f"{name}_test.sv").write_text(tb)
    answers = [f"```verilog\nmodule TopModule({port}); assign y = a {op} b; endmodule\n```" for op in "|&"]

    class Writer(ScriptedModel):
        def chat(self, messages, tools=None, **options):
            return Reply(answers.pop(0), completion_tokens=9)

    solved = evals.verilog_task(Writer(), tmp_path, "good", 3, {})
    assert solved["solvable"] and solved["passed_at"] == 2
    refused = evals.verilog_task(Writer(), tmp_path, "broken", 3, {})
    assert not refused["solvable"] and refused["passed_at"] == 0 and refused["completion_tokens"] == 0
