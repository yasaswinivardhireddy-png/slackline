// Dashboard for Slackline. Plain modules and SVG: no build step, so it also works on an isolated network.
import { bars, gantt, lines, scatter, waveform } from "./charts.js";

const view = document.getElementById("view");
const escape = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const seconds = (s) => (s >= 90 ? `${(s / 60).toFixed(1)} min` : `${s.toFixed(s < 10 ? 1 : 0)} s`);
const when = (t) => new Date(t * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
let timer = 0;

async function api(path, body) {
  const response = await fetch(`/api/${path}`, body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail ?? response.statusText);
  return response.json();
}

const card = (width, title, body) => `<section class="card ${width}"><h2>${title}</h2>${body}</section>`;
const kpi = (value, label, tone = "") => `<section class="card kpi w3"><b class="${tone}">${value}</b><span>${label}</span></section>`;
const code = (text, hits = []) => {
  const marked = new Set(hits);
  return `<pre tabindex="0" aria-label="RTL source">${text.trimEnd().split("\n")
    .map((l, i) => `<span data-n="${i + 1}"${marked.has(i + 1) ? ' class="hit"' : ""}>${escape(l) || " "}</span>`).join("")}</pre>`;
};
const diff = (text) => `<pre class="diff" tabindex="0" aria-label="Patch">${text.trimEnd().split("\n")
  .map((l) => `<span class="${l[0] === "+" ? "add" : l[0] === "-" ? "del" : ""}">${escape(l) || " "}</span>`).join("")}</pre>`;

// --- Overview ---

async function overview(render) {
  const [runs, evaluations] = await Promise.all([api("runs"), api("evaluations")]);
  const last = runs.find((r) => !r.open);
  const debug = Object.values(evaluations.debug?.debug ?? {})[0]?.agent;
  render(`<h1>Overview</h1><p class="lead">Regressions, silicon cost and debug agents for all blocks.</p><div class="grid">
    ${kpi(last ? `${((100 * last.passed) / last.jobs).toFixed(0)}%` : "–", "jobs passed in the last run", last?.failed ? "no" : "ok")}
    ${kpi(last ? seconds(last.seconds) : "–", `for ${last?.jobs ?? 0} jobs, ${last?.cached ?? 0} from the cache`)}
    ${kpi(debug ? `${debug.fixed}/${debug.tasks}` : "–", "benchmark bugs repaired by the agent", "ok")}
    ${kpi(debug ? debug.accepted_but_wrong : "–", "wrong patches that passed the checks", debug?.accepted_but_wrong ? "no" : "ok")}
    ${card("w8", "Run time by regression", runs.length ? lines([{ name: "seconds", points: [...runs].reverse().map((r, i) => ({ x: i, y: r.seconds, label: `${when(r.created)}: ${seconds(r.seconds)}, ${r.cached} cached` })) }], { unit: "s" }) : "<p class=dim>No runs yet.</p>")}
    ${card("w4", "Start a regression", `<form id="start"><label>Seeds for each block<input name="seeds" type="number" min="1" max="200" value="5" required></label><button>Start</button></form><p id="started" role="status" class="dim">A worker has to be running.</p>`)}
    ${card("", "Recent runs", `<div class="scroll"><table><thead><tr><th>Run</th><th>Started</th><th>Revision</th><th class=n>Jobs</th><th class=n>Passed</th><th class=n>Failed</th><th class=n>Cached</th><th class=n>Time</th></tr></thead><tbody>
      ${runs.slice(0, 12).map((r) => `<tr><td><a href="#flow/${r.id}">${r.id}</a></td><td>${when(r.created)}</td><td>${escape(r.revision || "–")}</td><td class=n>${r.jobs}</td><td class=n>${r.passed}</td><td class="n ${r.failed ? "no" : ""}">${r.failed}</td><td class=n>${r.cached}</td><td class=n>${r.open ? `${r.open} open` : seconds(r.seconds)}</td></tr>`).join("")}</tbody></table></div>`)}
  </div>`);
  document.getElementById("start").onsubmit = async (event) => {
    event.preventDefault();
    const status = document.getElementById("started");
    try {
      const { run } = await api("runs", { seeds: Number(new FormData(event.target).get("seeds")) });
      status.innerHTML = `Started <a href="#flow/${run}">${run}</a>.`;
    } catch (error) { status.textContent = error.message; }
  };
}

// --- Debug ---

async function debug(render, selected) {
  const designs = (await api("designs")).filter((d) => d.bugs.length);
  const bug = selected || designs[0].bugs[0];
  const failure = await api(`bugs/${bug}`);
  render(`<h1>Debug</h1><p class="lead">A failing simulation, the waveform around the first mismatch and the statements that drive the wrong signal.</p>
    <div class="bar"><label>Failure<select id="bug">${designs.map((d) => `<optgroup label="${d.name}">${d.bugs.map((b) => `<option${b === bug ? " selected" : ""}>${b}</option>`).join("")}</optgroup>`).join("")}</select></label>
    <button id="agent">Start the agent</button></div>
    <div class="grid">
      ${card("", failure.waves ? `Cycle ${failure.cycle}: ${escape(failure.signals.join(", "))} differs from the reference model` : escape(failure.status), failure.waves ? waveform(failure) : `<pre>${escape(failure.log)}</pre>`)}
      ${card("w6", "RTL, with the drivers of the wrong signal marked", code(failure.rtl, failure.lines))}
      ${card("w6", "Agent", `<div id="session" aria-live="polite"><p class="dim">The agent reads this page's evidence, asks for more signals when it needs them, and proposes a patch. A patch counts only after lint, simulation and proof.</p></div>`)}
    </div>`);
  const pane = view.querySelector("pre"), marked = pane.querySelector(".hit");
  if (marked) pane.scrollTop = marked.offsetTop - pane.offsetTop - 60;
  document.getElementById("bug").onchange = (event) => { location.hash = `debug/${event.target.value}`; };
  document.getElementById("agent").onclick = async (event) => {
    event.target.disabled = true;
    try {
      const { session } = await api("sessions", { design: failure.design, rtl: failure.rtl });
      follow(session, event.target);
    } catch (error) { document.getElementById("session").textContent = error.message; event.target.disabled = false; }
  };
}

async function follow(session, button) {
  const box = document.getElementById("session");
  if (!box) return;
  const s = await api(`sessions/${session}`);
  const names = { propose_fix: "Proposed a patch", show_wave: "Looked at the waveform", trace_signal: "Traced a driver", search_docs: "Searched the documents", answer: "Answered" };
  box.innerHTML = `<ol class="steps">${s.steps.map((step) => {
    const done = step.result.startsWith("Accepted"), rejected = step.result.startsWith("Rejected");
    return `<li class="${done ? "done" : rejected ? "rejected" : ""}"><b>${names[step.action] ?? escape(step.action)}</b> <span class="dim">${seconds(step.seconds)}</span><p>${escape(step.result.split("\n")[0])}</p></li>`;
  }).join("")}</ol>${s.state === "running" ? "<p class=dim>Thinking…</p>" : `<p><b class="${s.state === "fixed" ? "ok" : "no"}">${s.state}</b> ${escape(s.root_cause)}</p>${s.patch ? diff(s.patch) : ""}`}`;
  if (s.state === "running") timer = setTimeout(() => follow(session, button), 1000);
  else button.disabled = false;
}

// --- PPA ---

async function ppa(render, selected) {
  const [history, evaluations] = await Promise.all([api("ppa"), api("evaluations")]);
  const names = Object.keys(history).sort();
  const current = history[selected] ? selected : names[0];
  const latest = names.map((n) => ({ name: n, ...history[n].at(-1) }));
  const studies = evaluations.ppa?.studies ?? [];
  render(`<h1>Power, performance and area</h1><p class="lead">Every regression measures every block on the ASAP7 7 nm library, and an idea is accepted only with a proof that the block still does the same.</p><div class="grid">
    ${names.length ? card("w6", "Area and critical path of all blocks", scatter(latest.map((p) => ({ x: p.area_um2, y: p.delay_ps, label: p.name })), { x: "area (µm²)", y: "critical path (ps)" })) : card("w6", "Area and critical path", "<p class=dim>No measurements yet. Start a regression.</p>")}
    ${names.length ? card("w6", "Trend", `<label>Block<select id="block">${names.map((n) => `<option${n === current ? " selected" : ""}>${n}</option>`).join("")}</select></label>${lines([{ name: "area", points: history[current].map((p, i) => ({ x: i, y: p.area_um2, label: `${when(p.created)}: ${p.area_um2} µm², ${p.delay_ps} ps` })) }], { unit: "µm²" })}`) : ""}
    ${studies.length ? card("", "Ideas that an agent found and proved", `<div class="scroll"><table><thead><tr><th>Block</th><th>Goal</th><th class=n>Area</th><th class=n>Delay</th><th class=n>Power</th><th>Best idea</th></tr></thead><tbody>${studies.map((s) => `<tr><td>${s.design}</td><td>${s.goal}</td>${["area", "delay", "power"].map((k) => `<td class="n ${s[`${k}_change`] < 0 ? "ok" : ""}">${s[`${k}_change`] == null ? "–" : `${s[`${k}_change`] > 0 ? "+" : ""}${s[`${k}_change`]}%`}</td>`).join("")}<td>${escape((s.idea ?? "").replace(/^Idea:\s*/, ""))}</td></tr>`).join("")}</tbody></table></div>`) : ""}
  </div>`);
  document.getElementById("block")?.addEventListener("change", (event) => { location.hash = `ppa/${event.target.value}`; });
}

// --- Flow ---

async function flow(render, selected) {
  const runs = await api("runs");
  const id = selected || runs[0]?.id;
  if (!id) return render("<h1>Flow</h1><p class=lead>No runs yet. Start one from the overview.</p>");
  const run = await api(`runs/${id}`);
  const b = run.bottlenecks;
  render(`<h1>Flow</h1><p class="lead">Where the time of a regression goes. ${escape(b.advice)}</p>
    <div class="bar"><label>Run<select id="run">${runs.map((r) => `<option value="${r.id}"${r.id === id ? " selected" : ""}>${when(r.created)} · ${r.jobs} jobs</option>`).join("")}</select></label></div><div class="grid">
    ${kpi(seconds(run.seconds), "wall-clock time")}${kpi(run.jobs, "jobs")}${kpi(run.jobs ? `${Math.round((100 * run.cached) / run.jobs)}%` : "–", "answered from the cache")}${kpi(run.states.failed ?? 0, "failed jobs", run.states.failed ? "no" : "ok")}
    ${card("w6", "Work and waiting by step", b.steps.length ? bars(b.steps.map((s) => ({ name: `${s.step} (${s.jobs})`, parts: [{ name: "work", value: s.work }, { name: "waiting for a worker", value: s.wait }] })), { unit: "s" }) : "")}
    ${card("w6", "Critical path", b.critical_path.length ? gantt(b.critical_path) : "")}
    ${run.failures.length ? card("", "Failures", `<div class="scroll"><table><thead><tr><th>Job</th><th>First message</th></tr></thead><tbody>${run.failures.map((f) => `<tr><td>${f.job}</td><td>${escape((f.result.log ?? f.result.detail ?? f.result.error ?? JSON.stringify(f.result)).split("\n")[0])}</td></tr>`).join("")}</tbody></table></div>`) : ""}
  </div>`);
  document.getElementById("run").onchange = (event) => { location.hash = `flow/${event.target.value}`; };
  if (run.states.running || run.states.ready || run.states.waiting) timer = setTimeout(route, 2000);
}

// --- Models ---

async function models(render) {
  const e = await api("evaluations");
  const labels = { log: "One answer, simulator log only", trace: "One answer, waveform and driver trace", agent: "Agent: trace, tools and verification loop" };
  const debugRows = Object.entries(e.debug?.debug ?? {});
  const verilog = Object.entries(e.verilog?.["verilog-eval"] ?? {});
  const small = ["small_base", "small_sft", "small_dpo"].filter((k) => e[k]);
  const names = { small_base: "Before training", small_sft: "After SFT", small_dpo: "After SFT and DPO" };
  render(`<h1>Models</h1><p class="lead">The design tools are the judge. A fix counts when it is equivalent to the original block, and a module counts when it passes the benchmark's own testbench.</p><div class="grid">
    ${debugRows.map(([model, modes]) => card("w6", `RTL debug: ${escape(model)}`, bars(["log", "trace", "agent"].filter((m) => modes[m]).map((m) => ({ name: labels[m], parts: [{ name: "repaired", value: modes[m].fix_rate }] })), { unit: "%", max: 100 }))).join("")}
    ${verilog.map(([model, { agent }]) => card("w6", `VerilogEval, specification to RTL: ${escape(model)}`, bars(agent.pass_rate_by_round.map((v, i) => ({ name: i ? `After round ${i + 1}` : "First answer", parts: [{ name: "passed", value: v }] })), { unit: "%", max: 100 }))).join("")}
    ${small.length ? card("w6", "Post-training of a 0.5B model on held-out blocks", bars(small.map((k) => ({ name: names[k], parts: [{ name: "fixed by one of 8 answers", value: e[k].within_8 }] })), { unit: "%", max: 100 })) : ""}
  </div>`);
}

// --- Router ---

const pages = { overview, debug, ppa, flow, models };
const STALE = Symbol("stale");
let generation = 0;

async function route() {
  clearTimeout(timer);
  const mine = ++generation;
  // A page that finishes loading after the user has moved on must not replace the new page.
  const render = (html) => {
    if (mine !== generation) throw STALE;
    view.innerHTML = html;
  };
  const [page, argument] = location.hash.slice(1).split("/");
  const name = pages[page] ? page : "overview";
  for (const link of document.querySelectorAll("nav a")) {
    link.getAttribute("href") === `#${name}` ? link.setAttribute("aria-current", "page") : link.removeAttribute("aria-current");
  }
  document.title = `${name[0].toUpperCase()}${name.slice(1)} · Slackline`;
  try { await pages[name](render, argument && decodeURIComponent(argument)); } catch (error) {
    if (error !== STALE && mine === generation) view.innerHTML = `<h1>Something went wrong</h1><p class="lead">${escape(error.message)}</p>`;
  }
}

async function health() {
  const box = document.getElementById("health");
  try {
    const h = await api("health");
    box.textContent = `${h.database}, ${h.queued} jobs queued`;
  } catch { box.textContent = "server not reachable"; }
}

window.addEventListener("hashchange", () => { route(); view.focus(); });
route();
health();
setInterval(health, 5000);
