// End-to-end smoke test: for every map the server offers, load the app in a
// headless browser and walk the main paths (draw, search, select, lineage,
// Discover, colour modes, time ranges, the other arrangements), failing on any
// console error or failed request.
//   bun tools/smoke.mjs [base url, default http://localhost:4600]
//   BROWSER=webkit bun tools/smoke.mjs
import { chromium, webkit } from "playwright";

const base = (process.argv[2] ?? "http://localhost:4600").replace(/\/$/, "");
const { maps } = await (await fetch(base + "/api/maps")).json();
// BROWSER=webkit runs the same checks in Safari's engine
const browser =
  process.env.BROWSER === "webkit"
    ? await webkit.launch()
    : await chromium.launch({ args: ["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] });
let failed = 0;

for (const map of maps) {
  const problems = [];
  const check = (ok, what) => {
    if (!ok) problems.push(what);
  };
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on("console", (m) => m.type() === "error" && problems.push("console: " + m.text()));
  page.on("pageerror", (e) => problems.push("exception: " + e.message));
  page.on("response", (r) => r.status() >= 400 && problems.push(`HTTP ${r.status()} ${r.url()}`));
  try {
    await page.goto(`${base}/?map=${map.name}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(1200);
    const drawn = await page.evaluate(() => window.__map?.renderer.stats.points ?? 0);
    check(drawn > 300, `only ${drawn} dots drawn on the home view`);

    // the most cited paper must be findable by title, and open with its details
    const top = (await (await fetch(`${base}/m/${map.name}/api/lists?kind=top&limit=3`)).json()).items[0];
    await page.click(".search input");
    await page.keyboard.type(top.title.slice(0, 60), { delay: 4 });
    await page.waitForSelector(".result", { timeout: 5000 });
    const first = await page.textContent(".result .t");
    check(first?.trim() === top.title.trim(), `search for "${top.title.slice(0, 40)}" gave "${first?.slice(0, 40)}" first`);
    await page.keyboard.press("Enter");
    await page.waitForSelector(".detail h2", { timeout: 5000 });
    await page.waitForTimeout(1300);
    check((await page.textContent(".detail h2"))?.trim() === top.title.trim(), "detail panel shows a different paper");
    const links = await page.locator(".detail .links a").evaluateAll((as) =>
      as.map((a) => ({ label: a.innerText, href: a.href, target: a.target, rel: a.rel, y: a.getBoundingClientRect().top })));
    check(links.length >= 2 && new Set(links.map((a) => a.href)).size === links.length, "missing or duplicate paper links");
    check(links.every((a) => /^https?:\/\//.test(a.href) && a.target === "_blank" && a.rel.includes("noreferrer")),
      "paper links must open external web pages safely");
    check(links[0]?.y < (await page.locator(".detail .tiles").boundingBox()).y, "paper links are below the citation stats");
    const { paper } = await (await fetch(`${base}/m/${map.name}/api/paper/${top.pid}`)).json();
    const action = paper.location ? (paper.location.is_open ? "Read paper" : "Source page")
      : paper.doi ? "Paper page" : "Find on Scholar";
    check(links[0]?.label.startsWith(action), `expected ${action} to be the first paper link`);
    check((await page.locator(".chart .bar").count()) > 0, "no citation histogram");
    check((await page.locator(".detail .pitem").count()) > 0, "no cited-by / reference rows");

    // the chart's table twin, and paging through the neighbour list
    await page.click(".chart-toggle");
    check((await page.locator(".table-view tr").count()) > 2, "histogram table view is empty");
    await page.click(".chart-toggle");
    check((await page.locator(".chart .bar").count()) > 0, "chart did not come back from the table view");
    const before = await page.locator(".detail .pitem").count();
    const more = page.locator(".more");
    if (await more.count()) {
      await more.click();
      await page.waitForTimeout(700);
      check((await page.locator(".detail .pitem").count()) > before, "'Show more' added no rows");
    }
    // a shared link must reopen the same paper
    await page.waitForTimeout(500);
    const shared = page.url();
    check(/[#&]p=\d+/.test(shared), "address does not carry the selected paper");
    const again = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    await again.goto(shared, { waitUntil: "networkidle" });
    await again.waitForSelector(".detail h2", { timeout: 6000 }).catch(() => {});
    check((await again.textContent(".detail h2").catch(() => ""))?.trim() === top.title.trim(), "shared link did not reopen the paper");
    await again.close();

    await page.click(".tab[data-tab=lineage]");
    await page.waitForTimeout(1500);
    check((await page.locator(".detail .pitem").count()) > 0, "lineage list is empty");
    await page.keyboard.press("Escape");

    await page.click(".pill");
    await page.waitForSelector(".pitem.ranked", { timeout: 5000 });
    for (const kind of ["hot", "enduring", "view"]) {
      await page.click(`.kinds .chip[data-kind=${kind}]`);
      await page.waitForTimeout(500);
    }
    check((await page.locator(".pitem.ranked").count()) > 0, "Discover > In view is empty");
    await page.click(".detail .icon-btn.close");

    for (const mode of ["halflife", "recent", "pace", "area"]) {
      await page.click(`.legend .seg button[data-mode=${mode}]`);
      await page.waitForTimeout(150);
    }
    // time: a preset, a range dragged out on the axis, and back to everything
    const span = () => page.evaluate(() => { const m = window.__map, b = m.view.bounds(); return [m.view.year(Math.max(0, b.y0)), m.view.year(Math.min(1, b.y1))]; });
    await page.locator(".range button", { hasText: "10y" }).click();
    await page.waitForTimeout(1100);
    const ten = await span();
    check(ten[1] - ten[0] > 8 && ten[1] - ten[0] < 13, `the 10-year preset shows ${ten.map((y) => y.toFixed(1)).join(" to ")}`);
    check((await page.locator(".range button.on").textContent()) === "10y", "the 10-year preset is not marked as chosen");
    await page.mouse.move(30, 300);
    await page.mouse.down();
    await page.mouse.move(30, 600, { steps: 8 });
    await page.mouse.up();
    await page.waitForTimeout(900);
    const dragged = await span();
    check(dragged[1] - dragged[0] < (ten[1] - ten[0]) * 0.75, `dragging on the time axis did not narrow the years (${dragged.map((y) => y.toFixed(1)).join(" to ")})`);
    check((await page.locator(".range button.on").count()) === 0, "a preset is still marked after dragging a range");
    await page.locator(".range button", { hasText: "All" }).click();
    await page.waitForTimeout(1100);
    const back = await span();
    check(back[1] - back[0] > 80, `'All' shows only ${back.map((y) => y.toFixed(1)).join(" to ")}`);
    await page.mouse.move(700, 450);
    // zoom in a few levels and make sure tiles keep arriving
    await page.mouse.move(700, 450);
    for (let i = 0; i < 12; i++) {
      await page.mouse.wheel(0, -300);
      await page.waitForTimeout(60);
    }
    await page.waitForTimeout(1500);
    const deep = await page.evaluate(() => window.__map.renderer.stats);
    check(deep.points > 100, `only ${deep.points} dots drawn after zooming in`);
    // hovering and clicking a dot in the middle of the screen
    const target = await page.evaluate(() => {
      const m = window.__map;
      const hit = m.drawList.flatMap((it) => (it.alpha > 0.9 && it.tile.n ? [it.tile] : []))[0];
      if (!hit) return null;
      const x = hit.x[0] / 4294967296, y = hit.y[0] / 4294967296;
      m.flyTo(x, y, hit.level, 0);
      return { title: hit.titles[0], sx: m.view.sx(x), sy: m.view.sy(y) };
    });
    if (target) {
      await page.waitForTimeout(900);
      // the map is below the bar: its own coordinates start at its corner, not the window's
      const box = await page.locator(".map").boundingBox();
      const px = box.x + target.sx, py = box.y + target.sy;
      await page.mouse.move(px, py);
      await page.waitForTimeout(400);
      check((await page.locator(".tip").count()) === 1, "no tooltip when hovering a dot");
      await page.mouse.click(px, py);
      await page.waitForSelector(".detail h2", { timeout: 5000 }).catch(() => {});
      check((await page.textContent(".detail h2").catch(() => ""))?.trim() === target.title.trim(), "clicking a dot opened a different paper");
    } else problems.push("no tile to click on");
    // the other arrangements: each must draw, keep the selection, and agree with the server about where papers are
    for (const lens of ["cites", "now", "life", "field"]) {
      if (!(await page.locator(`.lens button[data-lens=${lens}]`).count())) {
        problems.push(`no "${lens}" arrangement offered`);
        continue;
      }
      await page.click(`.lens button[data-lens=${lens}]`);
      await page.waitForTimeout(2200);
      const st = await page.evaluate(() => {
        const m = window.__map;
        const it = m.drawList.find((d) => d.alpha > 0.9 && d.tile.n);
        return { lens: m.currentLens, moving: !!m.shift, points: m.renderer.stats.points, streams: m.streams, pid: it?.tile.pid[0], x: it ? it.tile.x[0] / 4294967296 : null };
      });
      check(st.lens === lens && !st.moving, `switching to "${lens}" ended in "${st.lens}"${st.moving ? ", still moving" : ""}`);
      check(st.points > 100, `only ${st.points} dots drawn in the "${lens}" arrangement`);
      check(lens === "field" ? st.streams === 1 : st.streams === 0, `streams drawn at ${st.streams} in the "${lens}" arrangement`);
      check(lens === "field" ? !/[#&]a=/.test(page.url()) : page.url().includes(`a=${lens}`), `address does not carry the "${lens}" arrangement`);
      check((await page.locator(".detail h2").count()) === 1, `the selection was lost going to "${lens}"`);
      if (st.pid !== undefined) {
        const where = (await (await fetch(`${base}/m/${map.name}/api/papers?pids=${st.pid}&lens=${lens}`)).json()).items[0];
        check(Math.abs(where.x - st.x) < 1e-6, `"${lens}": paper ${st.pid} is at ${st.x} in its tile but ${where.x} according to the server`);
      }
    }
    // nothing should still be animating once the map has settled
    await page.waitForTimeout(1500);
    const idle = await page.evaluate(async () => {
      const m = window.__map;
      let n = 0;
      const o = m.frame.bind(m);
      m.frame = (t) => { n++; o(t); };
      await new Promise((r) => setTimeout(r, 1200));
      m.frame = o;
      return n;
    });
    check(idle === 0, `${idle} frames drawn while idle`);
  } catch (e) {
    problems.push("test aborted: " + String(e.message).split("\n")[0]);
  }
  await page.close();
  console.log(`${problems.length ? "FAIL" : "ok  "}  ${map.name.padEnd(8)} ${map.label} (${map.papers.toLocaleString()} papers)`);
  for (const p of [...new Set(problems)].slice(0, 8)) console.log("        " + p);
  failed += problems.length ? 1 : 0;
}
await browser.close();
process.exit(failed ? 1 : 0);
