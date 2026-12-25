// End-to-end test of the dashboard in a real browser, with screenshots and an accessibility check of every page.
//   node tests/dashboard.mjs http://localhost:8000 screenshots
import assert from "node:assert/strict";
import { mkdirSync } from "node:fs";
import { AxeBuilder } from "@axe-core/playwright";
import { chromium } from "playwright";

const [base, folder] = process.argv.slice(2);
mkdirSync(folder, { recursive: true });
const browser = await chromium.launch();

for (const colorScheme of ["dark", "light"]) {
  const context = await browser.newContext({ viewport: { width: 1360, height: 900 }, colorScheme });
  const page = await context.newPage();
  const problems = [];
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));

  // The first regression did real work; later ones come from the cache.
  const runs = await (await fetch(`${base}/api/runs`)).json();
  const busiest = runs.reduce((a, b) => (b.seconds > a.seconds ? b : a)).id;
  for (const [name, hash, ready] of [
    ["overview", "overview", "table tbody tr"],
    ["debug", "debug/sync_fifo-h2", 'svg[aria-label^="Signals"]'],
    ["ppa", "ppa", 'svg[aria-label^="critical path"]'],
    ["flow", `flow/${busiest}`, 'svg[aria-label^="Jobs that set"]'],
    ["models", "models", "svg"],
  ]) {
    await page.goto(`${base}/#${hash}`);
    await page.waitForSelector(ready, { timeout: 30_000 });
    assert.equal(await page.locator("nav a[aria-current=page]").textContent(), name === "ppa" ? "PPA" : name[0].toUpperCase() + name.slice(1));
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${name} is wider than the window`);
    const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
    assert.deepEqual(violations.map((v) => `${name}: ${v.id} ${v.nodes[0].target}`), []);
    await page.screenshot({ path: `${folder}/${name}-${colorScheme}.png`, fullPage: true });
  }

  if (colorScheme === "dark") {
    // Another failure can be chosen, and a regression can be started, with the keyboard alone.
    await page.goto(`${base}/#debug/sync_fifo-h2`);
    await page.waitForSelector("#bug");
    await page.selectOption("#bug", "rv_alu-h2");
    await page.waitForFunction(() => document.querySelector("pre")?.textContent.includes("module rv_alu"));
    // Leaving a page before it has loaded: its late answer must not replace the new page.
    await page.goto(`${base}/#debug/uart_tx-h1`);
    await page.goto(`${base}/#overview`);
    await page.waitForSelector("#start");
    await page.waitForTimeout(3000);
    assert.equal(await page.locator("h1").textContent(), "Overview");
    await page.getByLabel("Seeds for each block").fill("1");
    await page.keyboard.press("Enter");
    await page.waitForSelector("#started a");
  }
  assert.deepEqual(problems, []);
  await context.close();
}
await browser.close();
console.log("dashboard: 5 pages, dark and light, no accessibility violations");
