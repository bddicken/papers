// Run with bun tools/navigation.mjs [base URL] or BROWSER=webkit for Safari.
import assert from "node:assert/strict";
import { chromium, webkit } from "playwright";

const base = (process.argv[2] ?? "http://localhost:4600").replace(/\/$/, "");
const browser = process.env.BROWSER === "webkit"
  ? await webkit.launch()
  : await chromium.launch({ args: ["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] });
try {
  const page = await browser.newPage({ viewport: { width: 1402, height: 876 }, reducedMotion: "no-preference" });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.setDefaultTimeout(10000);
  const ready = () => page.waitForFunction(() => {
    const m = window.__map;
    return m?.renderer.stats.points > 100 && !m.raf && !m.pendingLens && !m.shift && !m.anim;
  });
  const view = () => page.evaluate(() => window.__map.view.snapshot());
  const streams = async () => {
    await ready();
    assert(await page.evaluate(() => {
      const m = window.__map;
      return m.theme.style === "tide" && m.currentLens === "field" && m.opts.mode === "area" && m.streams === 1 && !!m.water?.raf;
    }), "Tide should show the field with an active current");
  };
  const picker = page.getByRole("combobox", { name: "Map style" });
  await page.goto(base + "/?map=cs", { waitUntil: "networkidle" });
  await streams();

  // Sample the actual paper positions, rather than relying on the pressed icons.
  const positions = () => page.evaluate(() => {
    const m = window.__map, v = m.view, points = {};
    for (const { tile, alpha } of m.drawList) {
      if (alpha < .5) continue;
      for (let i = 0; i < tile.n; ++i) {
        const x = v.sx(m.tx(tile, i)), y = v.sy(tile.y[i] / 4294967296);
        if (x >= v.inset.l && x <= v.w && y >= 0 && y <= v.h && !m.masked(x, y) && m.visible(tile, i)) {
          points[tile.pid[i]] = [x, y];
        }
      }
    }
    return points;
  });
  const checkTrack = async (selector) => {
    const aligned = await page.locator(selector).evaluate(el => {
      const css = getComputedStyle(el, "::before"), button = el.querySelector(".on");
      return parseFloat(css.transitionDuration) > 0 && css.content !== "none"
        && Math.abs(parseFloat(css.width) - button.offsetWidth) < 1
        && Math.abs(new DOMMatrix(css.transform).m41 - button.offsetLeft) < 1;
    });
    assert(aligned, selector + " should slide to its active button");
  };
  let before = await positions();
  for (const [mode, lens] of [["halflife", "life"], ["recent", "now"], ["pace", "cites"], ["area", "field"]]) {
    await page.click(`[data-mode=${mode}]`);
    await page.waitForFunction(id => window.__map.currentLens === id, lens);
    await ready();
    await checkTrack(".seg");
    await checkTrack(".lens");
    assert.equal(await page.locator(".lens .on").getAttribute("data-lens"), lens);
    const after = await positions();
    const common = Object.keys(after).filter(id => id in before);
    assert(common.length > 100 && common.filter(id => Math.abs(after[id][0] - before[id][0]) > 1).length > .8 * common.length,
      mode + " should move the papers horizontally");
    assert(common.every(id => Math.abs(after[id][1] - before[id][1]) < .1), "dates moved while changing colour");
    before = after;
  }
  await streams();
  for (const label of ["20y", "10y", "5y", "All"]) {
    await page.locator(".range button", { hasText: label }).click();
    await ready();
    await checkTrack(".range");
  }

  // A drag stays a box even when it crosses papers. Escape discards it.
  const map = await page.locator(".map").boundingBox();
  const initial = await view();
  const dragBox = async () => {
    await page.mouse.move(426, map.y + 105);
    assert.equal(await page.evaluate(() => window.__map.hover), null);
    await page.mouse.down();
    await page.mouse.move(972, map.y + 440, { steps: 10 });
    assert(await page.evaluate(() => window.__map.region && !window.__map.hover));
  };
  await dragBox();
  await page.keyboard.press("Escape");
  await page.mouse.up();
  assert.deepEqual(await view(), initial);
  await dragBox();
  await page.mouse.up();
  await ready();
  const zoomed = await view();
  assert(Math.abs(zoomed.kx / initial.kx - (map.width - 64) / 546) < .001);
  assert(Math.abs(zoomed.kx * zoomed.ratio / (initial.kx * initial.ratio) - map.height / 335) < .001);
  assert.equal(await page.locator(".range").evaluate(el => getComputedStyle(el, "::before").content), "none");
  await page.keyboard.down("Shift");
  await page.mouse.down();
  await page.mouse.move(852, map.y + 400, { steps: 8 });
  await page.mouse.up();
  await page.keyboard.up("Shift");
  await ready();
  const panned = await view();
  assert(panned.cx !== zoomed.cx && panned.kx === zoomed.kx && panned.ratio === zoomed.ratio, "Shift-drag should pan");
  await page.keyboard.press("0");
  await ready();

  // Closing a paper during a style change cancels the request for its new
  // coordinates. The return to the streams must still complete.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.waitForFunction(() => !window.__map.water.raf);
  const dot = await page.evaluate(() => {
    const p = window.__map.labelCandidates().find(p => p.sx > 200 && p.sx < 750 && p.sy > 50);
    return [p.sx, p.sy];
  });
  await page.mouse.click(dot[0], map.y + dot[1]);
  await page.waitForSelector(".detail h2");
  await page.click("[data-mode=recent]");
  await page.waitForFunction(() => window.__map.currentLens === "now");
  await page.route(/\/api\/paper\/\d+$/, async route => {
    await page.waitForTimeout(350);
    await route.continue();
  });
  await picker.click();
  await page.getByRole("option", { name: "Tide" }).click();
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => window.__map.currentLens === "field" && !window.__map.selected);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.waitForFunction(() => !!window.__map.water.raf);
  await streams();
  assert.deepEqual(errors, []);
  console.log("ok    Tide entry and return, paper movement, all three sliders, region zoom, cancellation and pan");
} finally {
  await browser.close();
}
