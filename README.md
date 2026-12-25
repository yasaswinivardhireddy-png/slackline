# Slackline

An AI-first workbench for RTL design and verification. Agents debug failing simulations and look for better
microarchitectures, and nothing they produce is believed: every change has to pass simulation, formal proof and synthesis
before an engineer sees it.

![Debug view: the waveform around the first mismatch, and the statements that drive the wrong signal](docs/images/debug.png)

Slackline runs on open tools (Verilator, Icarus Verilog, Yosys, SymbiYosys, OpenSTA) and on any OpenAI-compatible model
server. RTL is confidential, so the default is an open model on your own machine.

## What it does

- **Debug.** `slackline debug` takes a failing block to a verified patch. The agent gets the waveform around the first
  mismatch and the statements that drive the wrong signal, asks for more signals when it needs them, and proposes an edit.
  Rejected edits come back with the new waveform.
- **Power, performance and area.** `slackline idea` checks a rewrite of a block: is it formally equivalent, and what does it
  gain on a 7 nm library? Engineers and agents use the same harness, so their ideas can be compared. A failed idea comes back
  with the inputs that break it.
- **Regressions.** `slackline regress` runs lint, simulation, proofs and PPA for all blocks as a graph of jobs on any number
  of machines. Unchanged work comes from a cache, and the report says which jobs set the end of the run.
- **Dashboard, REST API and MCP.** The same tools are available in the browser, over HTTP, and to assistants such as VS Code
  and Claude through the Model Context Protocol.

## Results

The numbers come from the [workflows](.github/workflows) in this repository, which run on ordinary GitHub runners. Only the
post-training ran on a separate machine. The raw results are in [results/](results).

### Debug agent

94 bugs in 12 blocks (FIFO, arbiter, AXI4-Lite registers, TLB, branch predictor, DMA, UART, systolic MAC and others): 72
injected single-line bugs and 22 hand-written ones, some of which span several lines. The model is gpt-oss-20b, an open model
that runs on the CPU of the runner. A fix counts only when it is equivalent to the original block, which the agent never sees.

| Setting | Repaired | Rate | Tokens per bug | Time per bug |
|---|---:|---:|---:|---:|
| One answer from the simulator log | 58 of 94 | 62% | 458 | 120 s |
| One answer with the waveform and driver trace | 65 of 94 | 69% | 431 | 88 s |
| Agent: trace, tools and up to 4 checked patches | 87 of 94 | 93% | 5118 | 793 s |

The checks accepted 211 patches in these three settings, and 210 of them are formally proven equivalent to the original. 1 patch from a one-answer setting (tlb4) passed the simulation but failed the independent check with new stimulus. Since then a patch also has to pass eight fresh seeds, which catches this one. The agent's first patch was right for 70 bugs, and the loop repaired another 17. 7 bugs stayed open (axil_regs-h1, axil_regs-m6, dma_ctrl-m3, lsu_align-m6, rr_arbiter-h1, rr_arbiter-m1, tlb4-h1).

The first version of the agent repaired 76 of 94. Replaying its failures showed right diagnoses with edits in the wrong place, because models miscount lines. The second version therefore quotes the text it replaces instead of naming line numbers. It also sees the constants that the logic uses, and every rejected patch lets the model think longer.

### VerilogEval

[VerilogEval](https://github.com/NVlabs/verilog-eval) is NVIDIA's benchmark for writing RTL from a specification. With its first answer, the same model solves 100 of 156 problems (64%). With up to three repairs, in which it sees the compiler errors or the waveform around the first mismatch in the testbench of the benchmark, it solves 116 (74%). 4 problems (Prob082, Prob099, Prob141, Prob156) count as failed although nobody can solve them by the official rules: their own reference solutions do not pass.

### PPA ideas

In the last complete search the agent proposed 128 rewrites for 8 datapath blocks, with the goal of a smaller or of a faster version. 43 were not valid RTL, 51 computed something else, 26 brought no gain, and 8 were proven equivalent and better. The best versions of all searches, signed off with OpenSTA and gate-level switching activity on the ASAP7 7 nm library:

| Block | Goal | Area | Delay | Power |
|---|---|---:|---:|---:|
| max8 | area | −35% | −27% | −26% |
| max8 | delay | 0% | −57% | +7% |
| popcount32 | delay | +3% | −15% | +3% |
| requant8 | area and delay | −1% | −18% | −1% |

max8 is the comparator of a max-pooling unit; popcount32 counts ones; requant8 scales 24-bit sums back to 8 bits. The agent found nothing for the other 5 blocks, and it leaves room for engineers: a hand-written adder tree makes popcount32 41% faster for 12% more area. CI measures and proves the published versions again.

### Post-training

The tools can also be the teacher. Qwen2.5-Coder-0.5B was trained with LoRA for two epochs on 1,180 injected bugs from 34 small blocks, each confirmed by a failing simulation. The test is the 72 single-line bugs of the 12 benchmark blocks, which it has never seen:

| | First answer | Best of 8, chosen by simulation |
|---|---:|---:|
| Before training | 0% | 0% |
| Supervised fine-tuning | 12.5% | 19.4% |
| Then DPO on its own mistakes | 2.8% | 12.5% |

That is far behind the 20B model, but this one is 40 times smaller and a wrong answer costs only half a second of simulation. DPO made it worse: training on 208 pairs of a verified fix and a wrong answer lowered both rates, so the fine-tuned model without DPO is the one to use.

### Scheduler

2,000 jobs with dependencies ran on 6 worker processes and PostgreSQL while 40 workers were killed. 56 jobs were taken over by another worker, and 0 were lost, repeated or wrong. A regression of all blocks with 50 seeds has 632 jobs:

| Regression | Jobs from the cache | Time |
|---|---:|---:|
| First run, two worker processes | 0 | 40 s |
| Nothing changed | 632 | 1.9 s |
| One line changed in one block | 579 | 3.8 s |

## Try it

```console
$ docker compose up --build            # database, API and two workers; dashboard on http://localhost:8000
$ docker run --rm -v "$PWD:/work" slackline slackline sim sync_fifo --rtl /work/my_fifo.sv
```

Without a container, install the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build), then:

```console
$ pip install -e ".[server]" && python tools/fetch_pdk.py
$ export SLACKLINE_TOOLS=/opt/oss-cad-suite SLACKLINE_LLM_URL=http://localhost:8080/v1
$ slackline regress --seeds 20         # all blocks, all cores
$ slackline debug sync_fifo broken.sv --out fixed.sv
$ slackline idea popcount32 tree.sv --goal delay
```

The agent needs a model server, for example `llama-server -hf ggml-org/gpt-oss-20b-GGUF --jinja`. To use the tools from VS
Code, open the folder in its dev container or add `{"servers": {"slackline": {"command": "slackline", "args": ["mcp"]}}}` to
`mcp.json`.

## How it works

```mermaid
flowchart LR
  F[Failing simulation] --> T[Waveform and driver trace]
  T --> A[Agent]
  K[(Specifications, guidelines,<br>earlier fixes)] --> A
  A -->|edit| G{Lint, simulation,<br>assertions}
  G -->|rejected, with new waveform| A
  G -->|accepted| P[Patch and root cause]
  P --> K
```

**The trace narrows the search, and the loop does the rest.** [`trace.py`](src/slackline/trace.py) walks backwards through the elaborated
netlist from the first wrong output, through up to two registers and through memories. It returns the signals that can explain
the value, with their waveforms, and only the statements that drive them.

**The model never decides that a bug is fixed.** In [`agent.py`](src/slackline/agent.py) an edit quotes the lines
it replaces, changes at most 12 of them and stays out of the module header. It must compile, pass a constrained-random
simulation against the reference model, pass eight fresh seeds that the agent has not seen, and keep the assertions proven. The
agent cannot read the reference model or its internal signals.

**A cheap proof comes first.** [`formal.py`](src/slackline/formal.py) matches the registers of both versions by name and proves
all pairs together by induction, which takes well under a second for a local edit. Only what stays open goes to property
directed reachability and bounded model checking. Eight blocks have assertions of their own, and all of them are proven without
a bound, including one that follows an arbitrary entry through the FIFO.

**A contradiction proves everything.** A rewrite with two drivers for one output was once called equivalent, because a solver
can derive anything from a contradiction. Every proof now starts with a structural check for conflicting drivers and
combinational loops, and a PPA idea has to pass a simulation before it is proven.

**PPA is measured twice.** The search uses Yosys and ABC, which take about two seconds. Accepted ideas are signed off with
OpenSTA. The netlist is simulated against the RTL, and the switching activity of that simulation gives the power.

**The scheduler assumes that workers die.** [`sched.py`](src/slackline/sched.py) keeps jobs in PostgreSQL (or SQLite on one
machine). A worker holds a lease and renews it. If it disappears, another one takes the job over, and a late result of the first
is refused. Results are stored under a hash of all sources, parameters and tool versions, so a changed line reruns only the
jobs that depend on it.

**Search combines keywords and vectors.** Specifications, guidelines and verified fixes are chunked by section and ranked with
BM25 and embeddings (pgvector), merged by rank. A verified fix is added to the index.

**The tools are the teacher.** [`training/`](training) injects bugs into 34 small blocks, keeps those that fail in simulation,
and trains a 0.5B model on the original lines with LoRA. No benchmark block is used for training.

| Folder | Content |
|---|---|
| [src/slackline](src/slackline) | flow, agent, formal, PPA, scheduler, search, API and MCP server |
| [designs](designs) | `bench` with specifications, assertions and bugs, `ppa` with datapath blocks, `train` for post-training |
| [tb/uvm](tb/uvm) | UVM environment for the FIFO: sequences, scoreboard and coverage, run with Verilator |
| [tools/triage.pl](tools/triage.pl) | groups the failures of a regression by cause, for UVM, simulator and formal logs |
| [training](training) | dataset, LoRA, SFT, DPO and sampling |
| [Jenkinsfile](Jenkinsfile), [deploy/jenkins](deploy/jenkins) | nightly regression with a PPA gate; CI runs it on a real Jenkins |

## Limits

- The blocks are small (34 to 80 lines). Nothing here shows how the agent does on a full CPU core.
- The agent was improved with its failures on the same 94 bugs. Expect a lower rate on blocks it was not tuned with.
- The debug benchmark has a reference model, as a scoreboard in a real testbench does. Without one, the assertions alone catch
  44 of the 64 bugs in the blocks that have assertions.
- PPA is measured after synthesis, without placement and routing, on a predictive library. Compare the changes, not the
  absolute values.
- Commercial simulators and debuggers are not supported. The flow was built with their open equivalents.

## Licence

MIT. The merged cell library in [pdk/](pdk) comes from ASAP7 and keeps its BSD-3-Clause licence. VerilogEval (MIT) and the UVM
library (Apache-2.0) are downloaded when they are needed.
