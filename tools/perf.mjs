// Frame-time check: zoom and pan the live map in a headless browser and report
// how long each frame's JS takes and how regular the frames are.
//   bun tools/perf.mjs [url]          (BROWSER=webkit for Safari's engine)
import { chromium, webkit } from "playwright";

const browser =
  process.env.BROWSER === "webkit"
    ? await webkit.launch()
    : await chromium.launch({ args: ["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2 });
await page.goto(process.argv[2] ?? "http://localhost:4610/", { waitUntil: "networkidle" });
await page.waitForTimeout(1500);
const run = (name, steps, fn) =>
  page.evaluate(
    async ({ name, steps, fn }) => {
      const m = window.__map;
      const step = new Function("m", "i", fn);
      const cpu = [];
      const orig = m.frame.bind(m);
      m.frame = (t) => { const a = performance.now(); orig(t); cpu.push(performance.now() - a); };
      const gaps = [];
      let last = performance.now();
      for (let i = 0; i < steps; i++) {
        step(m, i);
        m.invalidate();
        await new Promise((r) => requestAnimationFrame(r));
        const now = performance.now();
        gaps.push(now - last);
        last = now;
      }
      m.frame = orig;
      const q = (a, p) => a.slice().sort((x, y) => x - y)[Math.min(a.length - 1, Math.floor(a.length * p))];
      const r = m.renderer.stats;
      return `${name.padEnd(26)} frame JS median ${q(cpu, 0.5).toFixed(1)} ms, p95 ${q(cpu, 0.95).toFixed(1)} ms | frame gap median ${q(gaps, 0.5).toFixed(1)} ms, p95 ${q(gaps, 0.95).toFixed(1)} ms | drawing ${r.tiles} tiles, ${r.points} dots, ${r.edges} links`;
    },
    { name, steps, fn },
  );
console.log(await run("idle redraw (home)", 120, ""));
console.log(await run("zoom in", 240, "m.view.zoomAt(900, 420, 1.022)"));
console.log(await run("pan at depth", 180, "m.view.pan(-6, 3)"));
console.log(await run("zoom out", 240, "m.view.zoomAt(900, 420, 1/1.022)"));
await page.evaluate(() => window.__map.home(false));
await page.waitForTimeout(800);
console.log(await run("pan (home zoom)", 180, "m.view.pan(i < 90 ? -5 : 5, i < 90 ? 3 : -3)"));
// the other arrangements: the slide between two of them, then moving around in one
for (const lens of ["cites", "life", "field"]) {
  console.log(await run(`slide to "${lens}"`, 70, `if (i === 0) m.setLens("${lens}")`));
  await page.waitForTimeout(700);
  if (lens !== "field") {
    console.log(await run(`zoom in ("${lens}")`, 160, "m.view.zoomAt(700, 420, 1.022)"));
    console.log(await run(`pan ("${lens}")`, 120, "m.view.pan(-6, 3)"));
    await page.evaluate(() => window.__map.home(false));
    await page.waitForTimeout(600);
  }
}
await browser.close();
