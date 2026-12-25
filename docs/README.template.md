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
  gain on a 7 nm library? Engineers and agents use the same harness, so their ideas can be compared.
- **Regressions.** `slackline regress` runs lint, simulation, proofs and PPA for all blocks as a graph of jobs on any number
  of machines. Unchanged work comes from a cache, and the report says which jobs set the end of the run.
- **Dashboard, REST API and MCP.** The same tools are available in the browser, over HTTP, and to assistants such as VS Code
  and Claude through the Model Context Protocol.

## Results

All numbers come from the [workflows](.github/workflows) in this repository, which run on ordinary GitHub runners. The raw
results are in [results/](results).

### Debug agent

94 bugs in 12 blocks (FIFO, arbiter, AXI4-Lite registers, TLB, branch predictor, DMA, UART, systolic MAC and others): 72
injected single-line bugs and 22 hand-written ones, some of which span several lines. The model is gpt-oss-20b, an open model
that runs on the CPU of the runner. A fix counts only when it is equivalent to the original block, which the agent never sees.

{{DEBUG_TABLE}}

### Specification to RTL

[VerilogEval](https://github.com/NVlabs/verilog-eval) is NVIDIA's benchmark with 156 problems. The model gets the testbench
result and the waveform up to the first mismatch after each failed attempt. As in other published agent results, the
benchmark's own testbench gives this feedback.

{{VERILOG_TABLE}}

### PPA ideas

{{PPA_TEXT}}

### Post-training

{{TRAIN_TEXT}}

### Scheduler

{{SCHED_TEXT}}

## Try it

```console
$ docker compose up --build            # database, API and two workers; dashboard on http://localhost:8000
$ docker run --rm slackline slackline sim sync_fifo --rtl my_fifo.sv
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

**The trace is what makes small models useful.** [`trace.py`](src/slackline/trace.py) walks backwards through the elaborated
netlist from the first wrong output, through up to two registers and through memories. It returns the signals that can explain
the value, with their waveforms, and only the statements that drive them.

**The model never decides that a bug is fixed.** [`agent.py`](src/slackline/agent.py) limits an edit to 12 lines and keeps it
out of the module header. It must compile, pass every seed of a constrained-random simulation against the reference model, and
keep the assertions proven. The agent cannot read the reference model or its internal signals.

**A cheap proof comes first.** [`formal.py`](src/slackline/formal.py) matches the registers of both versions by name and proves
all pairs together by induction, which takes well under a second for a local edit. Only what stays open goes to property
directed reachability and bounded model checking. Eight blocks have assertions of their own, and all of them are proven without
a bound, including one that follows an arbitrary entry through the FIFO.

**PPA is measured twice.** The search uses Yosys and ABC, which take about two seconds. Accepted ideas are signed off with
OpenSTA. The netlist is simulated against the RTL, and the switching activity of that simulation gives the power.

**The scheduler assumes that workers die.** [`sched.py`](src/slackline/sched.py) keeps jobs in PostgreSQL (or SQLite on one
machine). A worker holds a lease and renews it. If it disappears, another one takes the job over, and a late result of the first
is refused. Results are stored under a hash of all sources, parameters and tool versions, so a changed line reruns only the
jobs that depend on it.

**Search combines keywords and vectors.** Specifications, guidelines and verified fixes are chunked by section and ranked with
BM25 and embeddings (pgvector), merged by rank. A verified fix is added to the index.

**The tools are the teacher.** [`training/`](training) injects bugs into 34 small blocks, keeps those that fail in simulation,
and trains a 0.5B model on the original lines with LoRA. A second step builds preference pairs from the model's own wrong
answers. No benchmark block is used for training.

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
- The debug benchmark has a reference model, as a scoreboard in a real testbench does. Without one, the assertions alone catch
  44 of the 64 bugs in the blocks that have assertions.
- PPA is measured after synthesis, without placement and routing, on a predictive library. Compare the changes, not the
  absolute values.
- Commercial simulators and debuggers are not supported. The flow was built with their open equivalents.

## Licence

MIT. The merged cell library in [pdk/](pdk) comes from ASAP7 and keeps its BSD-3-Clause licence. VerilogEval (MIT) and the UVM
library (Apache-2.0) are downloaded when they are needed.
