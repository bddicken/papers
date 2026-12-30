// bun test tools/view.test.ts
import { expect, test } from "bun:test";
import type { Bands } from "../web/src/api";
import { themeOf, themeTokens } from "../web/src/map/theme";
import { View } from "../web/src/map/view";
import { Warp } from "../web/src/map/warp";

function checkEdges(v: View) {
  const epsilon = 1e-6;
  expect(v.sx(0)).toBeLessThanOrEqual(v.inset.l + epsilon);
  expect(v.sx(1)).toBeGreaterThanOrEqual(v.w - v.inset.r - v.cover.r - epsilon);
  expect(Math.min(v.sy(0), v.sy(1))).toBeLessThanOrEqual(v.inset.t + epsilon);
  expect(Math.max(v.sy(0), v.sy(1))).toBeGreaterThanOrEqual(v.h - v.inset.b - v.cover.b - epsilon);
}

test("zoom and pan cannot expose the outer edges, including after resize or time reversal", () => {
  const v = new View();
  for (const [w, h] of [[1402, 791], [375, 663], [844, 269], [2048, 1300]]) {
    v.w = w;
    v.h = h;
    v.inset.l = w <= 760 ? 44 : 64;
    for (const dir of [1, -1] as const) {
      v.dir = dir;
      for (const ratio of [.05, .66, 1, 4, 40]) {
        // A shared view made on a different screen can be far too small.
        Object.assign(v, { cx: -.4, cy: 1.4, kx: .1 * w, ratio });
        v.constrain();
        checkEdges(v);
        for (const sign of [-1, 1]) {
          v.zoomAt(w * .4, h * .75, 8);
          v.pan(sign * 1e8, sign * 1e8);
          checkEdges(v);
          v.zoomAt(w - 1, 1, 1e-10);
          checkEdges(v);
          const atLimit = v.snapshot();
          v.zoomAt(w * .15, h * .85, .25);
          expect(v.snapshot()).toEqual(atLimit);
        }
      }
    }
  }
});

test("squeezing the year axis stops at the bottom without changing horizontal zoom", () => {
  const v = new View();
  v.w = 1402;
  v.h = 791;
  v.fit(0, 1, .21, .99);
  const width = v.kx;
  v.stretchAt(240, .001);
  expect(v.kx).toBeCloseTo(width, 8);
  expect(v.ky).toBeCloseTo(v.h, 8);
  checkEdges(v);
  v.turn = 0; // halfway through the time flip
  const state = v.snapshot();
  v.constrain();
  expect(v.snapshot()).toEqual(state);
});

test("box zoom fits both axes in either direction, leaving the year gutter and open panel clear", () => {
  for (const dir of [1, -1] as const) {
    for (const cover of [{ r: 0, b: 0 }, { r: 409, b: 0 }, { r: 0, b: 330 }]) {
      const v = Object.assign(new View(), { w: 1440, h: 820, dir, cover });
      v.fit(0, 1, 0, 1);
      const start = v.snapshot();
      const a = v.regionTarget(320, 88, 731, 410);
      expect(a).toEqual(v.regionTarget(731, 410, 320, 88));
      expect(a).toEqual(v.regionTarget(320, 410, 731, 88));
      expect(v.snapshot()).toEqual(start);
      const to = Object.assign(new View(), v, a);
      expect(to.sx(v.wx(320))).toBeCloseTo(v.inset.l, 8);
      expect(to.sx(v.wx(731))).toBeCloseTo(v.w - cover.r, 8);
      expect(to.sy(v.wy(88))).toBeCloseTo(0, 8);
      expect(to.sy(v.wy(410))).toBeCloseTo(v.h - cover.b, 8);
      checkEdges(to);
    }
  }
});

test("box zoom ignores slips and respects scale limits even for thin rectangles", () => {
  const v = Object.assign(new View(), { w: 1440, h: 900, maxLevel: 3 });
  v.fit(0, 1, 0, 1);
  expect(v.regionTarget(120, 50, 123, 90)).toBeNull();
  expect(v.regionTarget(120, 50, 820, 53)).toBeNull();
  for (const [x, y] of [[128, 890], [1430, 58], [128, 58]]) {
    const to = Object.assign(new View(), v, v.regionTarget(120, 50, x, y));
    expect(to.kx).toBeLessThanOrEqual(to.maxK());
    expect(to.ratio).toBeGreaterThanOrEqual(.05);
    expect(to.ratio).toBeLessThanOrEqual(40);
    expect(to.sx(v.wx(120))).toBeGreaterThanOrEqual(v.inset.l - 1e-5);
    expect(to.sx(v.wx(x))).toBeLessThanOrEqual(v.w + 1e-5);
    expect(to.sy(v.wy(50))).toBeGreaterThanOrEqual(-1e-5);
    expect(to.sy(v.wy(y))).toBeLessThanOrEqual(v.h + 1e-5);
    checkEdges(to);
  }
});

test("Atlas, Tide and the legend share all eight research-area colours in both themes", () => {
  const slots = themeOf("dark", "tide").slots;
  expect(new Set(slots).size).toBe(8);
  for (const name of ["light", "dark"] as const) {
    for (const style of ["original", "tide"] as const) {
      const theme = themeOf(name, style);
      expect(theme.slots).toEqual(slots);
      const tokens = themeTokens(theme);
      slots.forEach((hex, i) => expect(tokens[`--s${i + 1}`]).toBe(hex));
    }
  }
});

test("a panel can uncover an edge paper without changing the zoom limit", () => {
  const v = new View();
  v.w = 1280;
  v.h = 820;
  v.fit(0, 1, 0, 1);
  const limit = v.minK();
  for (const cover of [{ r: 409, b: 0 }, { r: 0, b: 370 }]) {
    v.cover = cover;
    v.pan(-1e5, -1e5);
    expect(v.minK()).toBe(limit);
    expect(v.sx(1)).toBeCloseTo(v.w - cover.r);
    expect(v.sy(0)).toBeCloseTo(v.h - cover.b);
    checkEdges(v);
    v.cover = { r: 0, b: 0 };
    v.constrain();
    checkEdges(v);
  }
});

test("filtering changes detail continuously, including at both ends and on interruption", () => {
  const bands: Bands = {
    years: [2000, 2001, 2002], groups: [], topics: [],
    areas: [0, 1, 2, 3].map(slot => ({
      slot, rank: slot, name: "", key: "", short: "", papers: 1, id: slot, group: slot,
      lo: Array(3).fill(slot / 4), hi: Array(3).fill((slot + 1) / 4),
    })),
  };
  const warp = new Warp(bands, { y0: 2000, y1: 2002, t0: 2040 }, y => (y - 2000) / 2);
  const spread = () => warp.spread(0, 1);
  warp.setMask(1);
  warp.setMix(.5);
  const midway = spread();
  expect(midway).toBeGreaterThan(1);
  expect(midway).toBeLessThan(4);
  warp.setMask(3);
  expect(spread()).toBe(midway);
  warp.setMix(1 - 1e-8);
  const before = spread();
  warp.setMix(1);
  expect(spread()).toBeCloseTo(before, 6);
  expect(spread()).toBeCloseTo(2);
  warp.setMask(255);
  warp.setMix(1e-8);
  expect(spread()).toBeCloseTo(2, 6);
  warp.setMix(1);
  expect(spread()).toBe(1);
});
