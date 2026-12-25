// SVG charts. Every mark carries a <title>, so values are available to screen readers and on hover.
const COLORS = ["var(--accent)", "var(--warn)", "var(--blue)", "var(--violet)"];
const text = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const short = (v) => (Math.abs(v) >= 1000 ? `${(v / 1000).toFixed(1)}k` : Number(v.toFixed(v < 10 ? 1 : 0)).toString());

function ticks(max, count = 4) {
  const raw = (max || 1) / count, power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw);
  return Array.from({ length: Math.ceil((max || 1) / step) + 1 }, (_, i) => i * step);
}

const frame = (w, h, label, body) =>
  `<svg viewBox="0 0 ${w} ${h}" width="100%" role="img" aria-label="${text(label)}">${body}</svg>`;

export function lines(series, { unit = "" } = {}) {
  const w = 720, h = 230, left = 52, bottom = 24, top = 10;
  const all = series.flatMap((s) => s.points);
  const scale = ticks(Math.max(...all.map((p) => p.y)));
  const max = scale.at(-1), last = Math.max(1, ...all.map((p) => p.x));
  const x = (v) => left + ((w - left - 16) * v) / last;
  const y = (v) => top + (h - top - bottom) * (1 - v / max);
  const grid = scale.map((t) => `<line x1="${left}" x2="${w - 8}" y1="${y(t)}" y2="${y(t)}" stroke="var(--line)"/><text x="${left - 8}" y="${y(t) + 4}" text-anchor="end">${short(t)}</text>`).join("");
  const body = series.map((s, i) => `<polyline fill="none" stroke="${COLORS[i]}" stroke-width="2" points="${s.points.map((p) => `${x(p.x)},${y(p.y)}`).join(" ")}"/>` +
    s.points.map((p) => `<circle cx="${x(p.x)}" cy="${y(p.y)}" r="4" fill="${COLORS[i]}"><title>${text(p.label)}</title></circle>`).join("")).join("");
  return frame(w, h, `${series.map((s) => s.name).join(", ")} over time`, `${grid}<text x="${left}" y="${h - 4}">older</text><text x="${w - 8}" y="${h - 4}" text-anchor="end">newest, in ${unit}</text>${body}`);
}

export function scatter(points, axes) {
  const w = 620, h = 330, left = 56, bottom = 40, top = 12;
  const xs = ticks(Math.max(...points.map((p) => p.x))), ys = ticks(Math.max(...points.map((p) => p.y)));
  const x = (v) => left + ((w - left - 70) * v) / xs.at(-1), y = (v) => top + (h - top - bottom) * (1 - v / ys.at(-1));
  const grid = ys.map((t) => `<line x1="${left}" x2="${w - 8}" y1="${y(t)}" y2="${y(t)}" stroke="var(--line)"/><text x="${left - 8}" y="${y(t) + 4}" text-anchor="end">${short(t)}</text>`).join("") +
    xs.map((t) => `<text x="${x(t)}" y="${h - bottom + 18}" text-anchor="middle">${short(t)}</text>`).join("");
  // Labels move down until they no longer cover an earlier one.
  const placed = [];
  const marks = [...points].sort((a, b) => b.y - a.y).map((p) => {
    let ly = y(p.y) + 4;
    // A label goes to the left of its point when another point is in the way on the right.
    const left = points.some((q) => q !== p && x(q.x) > x(p.x) && x(q.x) < x(p.x) + 74 && Math.abs(y(q.y) - y(p.y)) < 10);
    const lx = left ? x(p.x) - 8 - 66 : x(p.x) + 8;
    while (placed.some((q) => Math.abs(q.y - ly) < 12 && Math.abs(q.x - lx) < 74)) ly += 4;
    placed.push({ x: lx, y: ly });
    return `<circle cx="${x(p.x)}" cy="${y(p.y)}" r="5" fill="var(--accent)"><title>${text(p.label)}: ${p.x} and ${p.y}</title></circle><text class="strong" x="${left ? x(p.x) - 8 : lx}" y="${ly}"${left ? ' text-anchor="end"' : ""}>${text(p.label)}</text>`;
  }).join("");
  return frame(w, h, `${axes.y} against ${axes.x}`, `${grid}<text x="${w - 8}" y="${h - 4}" text-anchor="end">${axes.x}</text><text x="${left + 4}" y="${top + 8}">${axes.y}</text>${marks}`);
}

export function bars(rows, { unit = "", max } = {}) {
  const w = 620, row = 44, h = rows.length * row + 6;
  const total = (r) => r.parts.reduce((a, p) => a + p.value, 0);
  const top = max ?? Math.max(...rows.map(total), 1e-9);
  const width = (v) => ((w - 90) * v) / top;
  const body = rows.map((r, i) => {
    let at = 0;
    const marks = r.parts.map((p, k) => {
      const rect = `<rect x="${at}" y="${i * row + 20}" width="${Math.max(width(p.value), p.value > 0 ? 1.5 : 0)}" height="14" rx="2" fill="${COLORS[k]}"><title>${text(r.name)}, ${text(p.name)}: ${p.value} ${unit}</title></rect>`;
      at += width(p.value);
      return rect;
    }).join("");
    return `<text class="strong" x="0" y="${i * row + 14}">${text(r.name)}</text>${marks}<text x="${at + 8}" y="${i * row + 32}">${unit === "%" ? `${total(r)}%` : `${short(total(r))} ${unit}`}</text>`;
  }).join("");
  const legend = rows[0]?.parts.length > 1 ? `<p class="legend">${rows[0].parts.map((p, k) => `<span><i style="background:${COLORS[k]}"></i>${text(p.name)}</span>`).join("")}</p>` : "";
  return legend + frame(w, h, rows.map((r) => `${r.name}: ${short(total(r))} ${unit}`).join("; "), body);
}

export function gantt(path) {
  const w = 620, row = 34, h = path.length * row + 8;
  const total = path.reduce((a, j) => a + j.wait + j.work, 0) || 1;
  let at = 0;
  const body = path.map((j, i) => {
    const px = (v) => ((w - 10) * v) / total, y = i * row + 18;
    const start = at;
    at += j.wait + j.work;
    return `<text class="strong" x="${Math.min(px(start), w - 200)}" y="${y - 4}">${text(j.job)}: ${j.work.toFixed(1)} s</text>
      <rect x="${px(start)}" y="${y}" width="${px(j.wait)}" height="8" fill="var(--warn)"><title>waited ${j.wait} s</title></rect>
      <rect x="${px(start + j.wait)}" y="${y}" width="${Math.max(px(j.work), 1.5)}" height="8" fill="var(--accent)"><title>ran ${j.work} s</title></rect>`;
  }).join("");
  return `<p class="legend"><span><i style="background:var(--accent)"></i>work</span><span><i style="background:var(--warn)"></i>waiting for a worker</span></p>` + frame(w, h, "Jobs that set the end of the run", body);
}

export function waveform({ cycles, cycle, waves }) {
  const names = 150, cell = 56, row = 30, w = names + cell * cycles.length + 8, h = row * waves.length + 26;
  const radix = (v, width) => (/[xz]/.test(v) ? "x" : width <= 4 ? String(parseInt(v, 2)) : `0x${BigInt(`0b${v}`).toString(16).toUpperCase()}`);
  const fail = cycles.indexOf(cycle);
  const head = `<rect x="${names + fail * cell}" y="0" width="${cell}" height="${h}" fill="var(--bad)" opacity=".13"/>` +
    cycles.map((c, i) => `<text x="${names + i * cell + cell / 2}" y="14" text-anchor="middle">${c}</text><line x1="${names + i * cell}" x2="${names + i * cell}" y1="20" y2="${h}" stroke="var(--line)"/>`).join("");
  const body = waves.map((s, r) => {
    const high = 26 + r * row, low = high + 18, expected = s.name.endsWith("_expected");
    const color = s.wrong ? "var(--bad)" : expected ? "var(--accent)" : "var(--blue)";
    let shape = "";
    if (s.width === 1) {
      const level = (v) => (v === "1" ? high : v === "0" ? low : (high + low) / 2);
      shape = `<polyline fill="none" stroke="${color}" stroke-width="1.8" points="${s.values.map((v, i) => `${names + i * cell},${level(v)} ${names + (i + 1) * cell},${level(v)}`).join(" ")}"/>`;
    } else {
      for (let i = 0; i < s.values.length; ) {
        let j = i;
        while (j < s.values.length && s.values[j] === s.values[i]) j++;
        const a = names + i * cell, b = names + j * cell, mid = (high + low) / 2;
        shape += `<path d="M${a} ${mid}L${a + 4} ${high}H${b - 4}L${b} ${mid}L${b - 4} ${low}H${a + 4}Z" fill="none" stroke="${color}" stroke-width="1.5"/><text class="mono strong" x="${(a + b) / 2}" y="${mid + 4}" text-anchor="middle">${radix(s.values[i], s.width)}</text>`;
        i = j;
      }
    }
    return `<text class="mono ${s.wrong || expected ? "strong" : ""}" x="0" y="${low - 4}">${text(s.name)}</text>${shape}`;
  }).join("");
  return `<div class="scroll" tabindex="0" role="group" aria-label="Waveform"><svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="Signals from cycle ${cycles[0]} to ${cycles.at(-1)}, first failure in cycle ${cycle}">${head}${body}</svg></div>`;
}
