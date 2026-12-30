// End-to-end checks for illustrated research streams. Run against a built
// server with bun tools/styles.mjs [base URL], or BROWSER=webkit for Safari.
import assert from "node:assert/strict";
import { chromium, webkit } from "playwright";

const base = (process.argv[2] ?? "http://localhost:4600").replace(/\/$/, "");
const browser = process.env.BROWSER === "webkit"
  ? await webkit.launch()
  : await chromium.launch({ args: ["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] });
const errors = [];
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce", colorScheme: "dark" });
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (msg) => { if (msg.type() === "error") errors.push(msg.text()); });
  page.setDefaultTimeout(7000);
  const picker = page.getByRole("combobox", { name: "Map style" });
  const style = (id) => page.waitForFunction((s) => window.__map?.theme.style === s && !window.__map.raf, id);
  const ready = () => page.waitForFunction(() => window.__map?.renderer.stats.points > 100 && !window.__map.raf);
  const state = () => page.evaluate(() => {
    const m = window.__map;
    return { view: m.getState(), points: m.renderer.stats.points, mask: m.opts.mask, height: document.querySelector(".topbar").offsetHeight };
  });
  await page.goto(base + "/#style=unknown", { waitUntil: "networkidle" });
  await ready();
  await style("original");
  const initial = await state();
  assert(await page.evaluate(() => {
    const title = document.querySelector(".brand .select-val, .brand small");
    const names = [title, ...document.querySelectorAll(".gname span")];
    return names.every((el) => getComputedStyle(el).textTransform === "uppercase" && el.scrollWidth <= el.clientWidth + 1)
      && [...document.querySelectorAll(".group:not(.reset)")].every((el) => getComputedStyle(el, "::before").content === "none");
  }), "category names should be uppercase, unclipped and free of dot markers");

  // The three independent layers stay available as icon buttons.
  for (const [name, key] of [["Citation links", "edges"], ["Paper titles", "labels"], ["Field names", "names"]]) {
    const button = page.getByRole("button", { name, exact: true });
    assert.equal(await button.textContent(), "");
    for (const value of [false, true]) {
      await button.click();
      await page.waitForFunction(([k, v]) => window.__map.opts[k] === v && !window.__map.raf, [key, value]);
      assert.equal(await button.getAttribute("aria-pressed"), String(value));
    }
  }
  assert.equal(await page.locator(".tools > :last-child").getAttribute("aria-label"), "Light theme");
  assert(await page.evaluate(() => {
    const v = window.__map.view;
    return Math.abs(v.sx(0) - v.inset.l) < .01 && Math.abs(v.sx(1) - v.w) < .01 && v.sy(0) >= v.h && v.sy(1) <= 0;
  }), "opening view leaves a margin");
  await page.getByRole("button", { name: "Zoom out" }).click();
  await page.keyboard.press("-");
  await ready();
  assert.deepEqual((await state()).view, initial.view, "zoomed out past the full-width view");

  // Moving through the menu previews the same view, without committing it.
  await picker.click();
  assert.deepEqual(await page.getByRole("option").allTextContents(), ["Atlas", "Tide"]);
  await page.locator('.select-menu [data-style="tide"]').hover();
  await style("tide");
  assert.deepEqual(await state(), initial, "style preview changed the camera, papers or controls");
  assert.equal(await page.evaluate(() => window.__map.water.gl.getError()), 0, "Tide WebGL error");
  assert(!page.url().includes("style=tide"), "hover committed Tide");
  await page.keyboard.press("Escape");
  await style("original");
  await picker.click();
  await page.keyboard.press("t");
  await page.keyboard.press("Enter");
  await style("tide");
  await page.waitForURL(/style=tide/);
  await page.reload({ waitUntil: "networkidle" });
  await ready();
  await style("tide");
  assert.equal(await page.evaluate(() => window.__map.water.raf), 0, "reduced motion should stop the current");
  assert.equal(await page.locator(".lens").evaluate(el => getComputedStyle(el, "::before").transitionDuration), "0s");

  // A wrapped title may need to move to either side. Keep the final
  // bounds in sync with the label layer, even after narrowing the card.
  const cardAt = (fraction, short = false) => page.evaluate(async ([fraction, short]) => {
    const m = window.__map, v = m.view;
    const sx = v.w * fraction, sy = v.h - 145;
    const title = short ? "Short title" : "A longer title that wraps over multiple lines. ".repeat(5);
    m.events.hover({ ...m.makeHit(m.drawList[0].tile, 0), sx, sy, title, byline: "A. Author", cites: 100 });
    await new Promise(requestAnimationFrame);
    const card = document.querySelector(".tip"), css = getComputedStyle(card);
    const { x0, y0, x1, y1 } = m.tip;
    if (x0 < 0 || x1 > v.w || y0 < 0 || y1 > v.h) throw new Error("hover card clipped");
    if (Math.abs(card.offsetLeft - x0) > 1 || Math.abs(card.offsetTop - y0) > 1
      || Math.abs(card.offsetWidth - (x1 - x0)) > 1 || Math.abs(card.offsetHeight - (y1 - y0)) > 1)
      throw new Error("label layer has stale card bounds");
    if (css.borderTopStyle !== "solid" || !(css.backdropFilter || css.webkitBackdropFilter)?.includes("blur("))
      throw new Error("hover card lost its border or backdrop blur");
    m.events.hover(null);
    return y0 > sy ? "below" : y1 < sy ? "above" : x0 > sx ? "right" : x1 < sx ? "left" : "overlap";
  }, [fraction, short]);
  assert.equal(await cardAt(.98, true), "below");
  assert.equal(await cardAt(.98), "left");
  assert.equal(await cardAt(.5), "right");

  // The wash changes gently with time. Solid dots must stay on the same
  // side of it across the whole map, including after an in-place theme swap.
  for (const theme of ["light", "dark"]) {
    await page.getByRole("button", { name: theme === "light" ? "Light theme" : "Dark theme" }).click();
    await page.waitForFunction((name) => window.__map.theme.name === name && !window.__map.raf, theme);
    const { drop, dots } = await page.evaluate(async () => {
      const m = window.__map, v = m.view, water = m.water.gl;
      m.invalidate();
      await new Promise(requestAnimationFrame);
      const pixel = new Uint8Array(4);
      const brightness = (gl, x, y) => {
        const col = Math.floor(x / v.w * gl.drawingBufferWidth);
        const row = gl.drawingBufferHeight - 1 - Math.floor(y / v.h * gl.drawingBufferHeight);
        gl.readPixels(col, row, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
        const [r, g, b, a] = pixel;
        return a > 220 ? (.213 * r + .715 * g + .072 * b) * 255 / a : null;
      };
      const wash = (y) => Array.from({ length: 15 }, (_, i) => brightness(water, v.sx((i + 1) / 16), v.h * y))
        .reduce((a, b) => a + b, 0) / 15;
      const dots = [[], []];
      for (const { sx, sy } of m.labelCandidates()) {
        if (Math.abs(sy / v.h - .5) < .1) continue;
        const value = brightness(m.renderer.gl, sx, sy);
        if (value !== null) dots[sy < v.h / 2 ? 0 : 1].push(value - brightness(water, sx, sy));
      }
      return { drop: wash(.12) - wash(.88), dots };
    });
    assert(drop > 5 && drop < 65, theme + " Tide should darken gently towards older papers");
    assert(dots.every((row) => row.length && row.every((d) => theme === "dark" ? d > 30 : d < -30)),
      theme + " Tide switched dot contrast across years");
  }
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.waitForFunction(() => window.__map.water.time > .1 && !window.__map.raf);
  await page.getByRole("button", { name: "Pause flow" }).click();
  await page.waitForFunction(() => !window.__map.water.raf);
  const stopped = await page.evaluate(() => window.__map.water.time);
  await page.waitForTimeout(160);
  assert.equal(await page.evaluate(() => window.__map.water.time), stopped);
  await page.getByRole("button", { name: "Play flow" }).click();
  await page.waitForFunction((t) => window.__map.water.time > t, stopped);

  // Hover and click a large real paper. Read the spring from the shader
  // across several frames, including its return to the original radius.
  const dot = await page.evaluate(() => {
    const m = window.__map;
    const p = m.labelCandidates().find((p) => p.sx > 60 && p.sx < m.view.w - 20 && p.sy > 15 && p.sy < m.view.h - 15);
    const box = document.querySelector(".map").getBoundingClientRect();
    const r = m.renderer;
    window.spring = [];
    const sample = () => {
      window.spring.push(r.gl.getUniform(r.pointProg, r.pu.u_bounce)[2]);
      if (performance.now() - m.hoverAt < 900) requestAnimationFrame(sample);
    };
    document.querySelector(".map").addEventListener("pointermove", () => requestAnimationFrame(sample), { once: true });
    return { x: box.x + p.sx, y: box.y + p.sy, pid: p.pid };
  });
  await page.mouse.move(dot.x, dot.y);
  await page.waitForSelector(".tip.floating");
  await page.waitForFunction(() => window.__map.water.drops.length && window.spring.some((v) => v > 0));
  await page.waitForFunction(() => {
    const { water, view } = window.__map;
    const drop = water.drops[0];
    if (!drop) return false;
    const [x, y] = water.gl.getUniform(water.gl.getParameter(water.gl.CURRENT_PROGRAM), water.u.ripple);
    return y < drop.y && Math.hypot((x - drop.x) * view.kx, (y - drop.y) * view.ky) > 3;
  });
  await page.waitForFunction(() => window.spring.at(-1) === 0 && performance.now() - window.__map.hoverAt > 900);
  assert.equal(await page.evaluate(() => window.__map.hover?.pid), dot.pid);
  await page.mouse.click(dot.x, dot.y);
  await page.waitForSelector(".detail h2");
  assert.equal(await page.evaluate(() => window.__map.selected.pid), dot.pid, "the spring changed the hit");
  await page.keyboard.press("Escape");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.waitForFunction(() => !window.__map.water.raf);

  // Filters change the mesh. Numeric colour and other arrangements must
  // leave the water behind and restore it on the return trip.
  await page.locator(".group").first().click();
  await page.waitForFunction(() => window.__map.opts.mask !== 255 && !window.__map.raf);
  // Bring blue and purple together. Sample just the water under the dots.
  // Red minus blue cancels the fine neutral grain in the moving reflections.
  await page.locator(".group").nth(4).click({ modifiers: ["Alt"] });
  await page.locator(".group").nth(7).click();
  await page.waitForFunction(() => window.__map.opts.mask === 144 && !window.__map.raf);
  const blend = await page.evaluate(() => {
    const m = window.__map, v = m.view, w = m.water, gl = w.gl;
    const bands = m.bandsDrawn();
    const row = bands.years.indexOf(Math.round(v.year(v.wy(v.h * .32))));
    const bank = bands.areas.filter(a => a.slot === 4).at(-1).hi[row];
    const x = Math.round(v.sx(bank)), y = Math.floor(v.sy(m.warp.rowY[row]));
    const pixels = new Uint8Array(49 * 4);
    w.paint(performance.now());
    gl.readPixels(x - 24, gl.drawingBufferHeight - 1 - y, 49, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    const hue = (i) => pixels[i * 4] - pixels[i * 4 + 2];
    const span = hue(48) - hue(0);
    const step = Math.max(...Array.from({ length: 48 }, (_, i) => Math.abs(hue(i + 1) - hue(i))));
    return { span, step, middle: (hue(24) - hue(0)) / span };
  });
  assert(blend.span > 10 && blend.step < blend.span * .3 && blend.middle > .25 && blend.middle < .75,
    "filtered neighbours should blend smoothly across their shared bank");

  // Isolate a hollow paper and two vertical links on the filtered map.
  // A settled screenshot misses the flash when the paper fades in late.
  const sketch = await page.evaluate(async () => {
    const m = window.__map, r = m.renderer, gl = r.gl, v = m.view;
    const sx = Math.floor(v.sx(.16)) + .5, sy = Math.floor(v.h / 2) + .5;
    const x = dy => m.warp.inv(v.wx(sx), v.wy(sy + dy));
    const ox = x(0), oy = v.wy(sy), cites = 50000;
    const draw = r.draw;
    let frame;
    r.draw = (_, f) => { frame = f; };
    m.invalidate();
    await new Promise(requestAnimationFrame);
    r.draw = draw;
    r.setHighlight({
      ox, oy, cites, points: new Float32Array([0, 0, cites, 4, 10, 0, 95]),
      edges: new Float32Array([
        0, 0, x(90) - ox, v.wy(sy + 90) - oy, 0, 100, 4, 0,
        x(-90) - ox, v.wy(sy - 90) - oy, 0, 0, 0, 100, 4, 0,
      ]),
    }, 1);
    const sample = wave => {
      r.draw([], { ...frame, waves: [1e9, wave] });
      const col = new Uint8Array(65 * 4);
      gl.readPixels(Math.floor(sx), gl.drawingBufferHeight - 1 - Math.floor(sy) - 32, 1, 65, gl.RGBA, gl.UNSIGNED_BYTE, col);
      return [-32, -3, 3, 32].map(dy => col[(32 + dy) * 4 + 3]);
    };
    const result = { shift: Math.abs(v.sx(ox) - sx), start: sample(0), growing: sample(45), done: sample(1e9) };
    r.setHighlight(null, 1);
    m.invalidate();
    return result;
  });
  assert(sketch.shift > 60, "the test paper must move when filtering");
  assert(sketch.growing[0] > 0 && sketch.growing[3] > 0, "both strokes should emerge from behind the paper");
  for (const i of [1, 2]) {
    assert(sketch.start[i] > 0, "the highlighted paper must be visible from the first frame");
    assert.equal(sketch.growing[i], sketch.start[i], "a growing stroke crossed the paper");
    assert.equal(sketch.done[i], sketch.start[i], "a finished stroke crossed the paper");
  }
  await page.locator(".group.reset").click();
  await page.waitForFunction(() => window.__map.opts.mask === 255);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.waitForFunction(() => !!window.__map.water.raf);
  for (const [off, on] of [["[data-mode=recent]", "[data-mode=area]"], ["[data-lens=cites]", "[data-lens=field]"]]) {
    if (!await page.locator(off).count()) continue;
    await page.locator(off).click();
    await page.waitForFunction(() => !window.__map.water.raf && !window.__map.shift);
    if (off.includes("data-lens")) {
      const track = await page.locator(".lens").evaluate(el => {
        const css = getComputedStyle(el, "::before");
        const button = el.querySelector('[aria-checked="true"]');
        return { duration: parseFloat(css.transitionDuration), x: new DOMMatrix(css.transform).m41, target: button.offsetLeft };
      });
      assert(track.duration > 0 && Math.abs(track.x - track.target) < 1, "arrangement highlight did not slide into place");
    }
    await page.locator(on).click();
    await page.waitForFunction(() => !!window.__map.water.raf && !window.__map.shift);
  }
  await page.keyboard.press("]");
  await style("original");
  await page.keyboard.press("[");
  await style("tide");

  // A second click must beat both retained focus and the delayed hover preview.
  const info = page.getByRole("button", { name: "How to read this" });
  const panel = page.getByRole("dialog", { name: "How to read this map" });
  await info.click();
  assert(await panel.isVisible(), "first click should open the guide immediately");
  await info.click();
  assert(!await panel.isVisible(), "second click should close the guide immediately");
  await page.waitForTimeout(300);
  assert(!await panel.isVisible(), "lingering hover reopened the guide");
  assert.equal(await info.getAttribute("aria-expanded"), "false");
  await page.mouse.move(10, 10);
  await info.hover();
  await panel.waitFor({ state: "visible" });
  await info.click();
  await page.mouse.move(10, 10);
  assert(await panel.isVisible(), "clicking a preview should pin it");
  await info.click();
  assert(!await panel.isVisible());
  await info.press("Enter");
  assert(await panel.isVisible());
  await info.press("Enter");
  assert(!await panel.isVisible(), "keyboard focus kept the guide open");

  await page.setViewportSize({ width: 375, height: 780 });
  await page.waitForFunction(() => window.__map.view.w === 375);
  assert.equal(await cardAt(.2), "right", "a title can wrap beside a paper on a narrow screen");
  assert.equal(await cardAt(.5), "above", "only go above when neither side has room");
  assert((await state()).height < 130, "phone controls wrapped onto a third row");
  await picker.click();
  const menu = await page.locator(".select.style .select-menu").boundingBox();
  assert(menu.x >= 0 && menu.x + menu.width <= 375, "style menu is clipped on a phone");
  await page.keyboard.press("Escape");
  await info.click();
  const guide = await panel.boundingBox();
  assert(guide.x >= 0 && guide.x + guide.width <= 375 && guide.y + guide.height <= 780, "guide is clipped on a phone");
  await info.click();
  assert(!await panel.isVisible(), "second click should close the phone guide");

  // A zoomed Retina page can have more than two device pixels per CSS pixel.
  // Check the real drawing buffers as well as the two label and grid canvases.
  const viewport = { width: 721, height: 540 };
  const zoomed = await browser.newPage({ viewport, deviceScaleFactor: 3, reducedMotion: "reduce" });
  zoomed.on("pageerror", (error) => errors.push(error.message));
  await zoomed.goto(base + "/#style=tide", { waitUntil: "networkidle" });
  const fullResolution = dpr => zoomed.waitForFunction(scale => {
    const m = window.__map;
    if (!m?.water || m.raf || !m.renderer.stats.points || devicePixelRatio !== scale) return false;
    const w = Math.round(m.view.w * scale), h = Math.round(m.view.h * scale);
    return [m.under, m.over].every(c => c.width === w && c.height === h)
      && [m.renderer.gl, m.water.gl].every(gl => gl.drawingBufferWidth === w && gl.drawingBufferHeight === h);
  }, dpr, { timeout: 5000 });
  await fullResolution(3);
  if (browser.browserType() === chromium) {
    // Change density twice on a settled page without resizing the map.
    const session = await zoomed.context().newCDPSession(zoomed);
    for (const deviceScaleFactor of [2.5, 1]) {
      await session.send("Emulation.setDeviceMetricsOverride", { ...viewport, deviceScaleFactor, mobile: false });
      // The metrics override alone doesn't dispatch resolution media queries.
      await zoomed.emulateMedia({ media: "screen" });
      await fullResolution(deviceScaleFactor);
    }
  }
  assert.deepEqual(errors, []);
  console.log("ok    style preview, shared view, motion, hover, selection, filters, arrangements, phone menu and pixel density");
} finally {
  await browser.close();
}
