// Screen recordings of the running app, as MP4s that play on a phone.
//   bun tools/record.mjs clips.mjs [out dir, default /tmp/rec] [--only name] [--theme light]
// clips.mjs default-exports [{ name, url?, w?, h?, run(page, h) }]. The helpers
// in `h` add what a headless browser does not show: a pointer, and a caption
// saying what is being demonstrated.
//   FFMPEG=/path/to/ffmpeg (any build with libx264); none is bundled.
import { chromium } from "playwright";
import { mkdirSync, rmSync, writeFileSync, existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";

const args = process.argv.slice(2);
const opt = (name, def) => {
  const i = args.indexOf("--" + name);
  return i >= 0 ? args[i + 1] : def;
};
const file = resolve(args[0]);
const outDir = resolve(args[1] && !args[1].startsWith("--") ? args[1] : "/tmp/rec");
const ffmpeg = process.env.FFMPEG ?? "/tmp/rec-tools/node_modules/ffmpeg-static/ffmpeg";
if (!existsSync(ffmpeg)) throw new Error(`no ffmpeg at ${ffmpeg}; set FFMPEG`);
const base = process.env.BASE ?? "http://localhost:4600";
const clips = (await import(file)).default.filter((c) => !opt("only") || c.name === opt("only"));
mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch({ args: ["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] });

for (const clip of clips) {
  const w = clip.w ?? 1400, h = clip.h ?? 860, dpr = clip.dpr ?? 2;
  const page = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: dpr, colorScheme: opt("theme", "dark") });
  const problems = [];
  page.on("pageerror", (e) => problems.push("exception: " + e.message));
  page.on("console", (m) => m.type() === "error" && problems.push("console: " + m.text()));
  await page.addInitScript(() => {
    addEventListener("DOMContentLoaded", () => {
      const css = document.createElement("style");
      css.textContent = `
        #rec-ptr { position: fixed; z-index: 99999; left: 0; top: 0; width: 22px; height: 22px; margin: -11px 0 0 -11px; border-radius: 50%;
          border: 2px solid #fff; background: rgba(255,255,255,.18); box-shadow: 0 0 0 1px rgba(0,0,0,.55); pointer-events: none; opacity: 0; transition: width .12s, height .12s, margin .12s, background .12s; }
        #rec-ptr.down { width: 14px; height: 14px; margin: -7px 0 0 -7px; background: rgba(255,255,255,.7); }
        #rec-cap { position: fixed; z-index: 99998; left: 50%; bottom: 26px; transform: translateX(-50%); max-width: 80%; padding: 10px 18px; border-radius: 8px;
          font: 600 21px/1.25 system-ui, sans-serif; color: #fff; background: rgba(0,0,0,.82); box-shadow: 0 0 0 1px rgba(255,255,255,.25); pointer-events: none; text-align: center; opacity: 0; transition: opacity .2s; }
        #rec-cap.on { opacity: 1; }`;
      document.head.append(css);
      const ptr = Object.assign(document.createElement("div"), { id: "rec-ptr" });
      const cap = Object.assign(document.createElement("div"), { id: "rec-cap" });
      document.body.append(ptr, cap);
      addEventListener("mousemove", (e) => { ptr.style.opacity = "1"; ptr.style.transform = `translate(${e.clientX}px, ${e.clientY}px)`; }, true);
      addEventListener("mousedown", () => ptr.classList.add("down"), true);
      addEventListener("mouseup", () => ptr.classList.remove("down"), true);
      window.__caption = (t) => { cap.textContent = t; cap.classList.toggle("on", !!t); };
    });
  });
  await page.goto(base + (clip.url ?? "/"), { waitUntil: "networkidle" });
  await page.waitForTimeout(clip.settle ?? 2600);

  let at = [w / 2, h / 2];
  const wait = (ms) => page.waitForTimeout(ms);
  const helpers = {
    wait,
    caption: (t) => page.evaluate((t) => window.__caption(t), t),
    /** glide the pointer there over `ms`, eased, so the eye can follow it */
    async move(x, y, ms = 600) {
      const [x0, y0] = at, n = Math.max(2, Math.round(ms / 16));
      for (let i = 1; i <= n; i++) {
        const u = i / n, e = u * u * (3 - 2 * u);
        await page.mouse.move(x0 + (x - x0) * e, y0 + (y - y0) * e);
        await wait(16);
      }
      at = [x, y];
    },
    async click(x, y, ms = 600) {
      await helpers.move(x, y, ms);
      await wait(120);
      await page.mouse.down();
      await wait(90);
      await page.mouse.up();
    },
    /** click the middle of an element */
    async press(css, ms = 600) {
      const b = await page.locator(css).first().boundingBox();
      await helpers.click(b.x + b.width / 2, b.y + b.height / 2, ms);
    },
    /** where a paper at world (x, y) is on the page */
    spot: (x, y) =>
      page.evaluate(([x, y]) => {
        const m = window.__map, r = document.querySelector(".map:last-child").getBoundingClientRect();
        return [r.left + m.view.sx(m.fx ? m.fx(x, y) : x), r.top + m.view.sy(y)];
      }, [x, y]),
  };

  // frames come as the compositor makes them; each carries its own time
  const dir = `${outDir}/.${clip.name}`;
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(dir, { recursive: true });
  const cdp = await page.context().newCDPSession(page);
  const frames = [];
  cdp.on("Page.screencastFrame", (f) => {
    cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }).catch(() => {});
    const name = `${dir}/${String(frames.length).padStart(5, "0")}.jpg`;
    writeFileSync(name, Buffer.from(f.data, "base64"));
    frames.push([name, f.metadata.timestamp]);
  });
  await cdp.send("Page.startScreencast", { format: "jpeg", quality: 92, everyNthFrame: 1 });
  await wait(300);
  await clip.run(page, helpers);
  await wait(500);
  await cdp.send("Page.stopScreencast");
  await page.close();

  const list = frames.map(([name, t], i) => `file '${name}'\nduration ${Math.max(0.001, (frames[i + 1]?.[1] ?? t + 0.04) - t).toFixed(4)}`).join("\n");
  writeFileSync(`${dir}/list.txt`, list + `\nfile '${frames[frames.length - 1][0]}'\n`);
  const out = `${outDir}/${clip.name}.mp4`;
  const r = spawnSync(ffmpeg, ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", `${dir}/list.txt`,
    "-vf", `scale=${clip.outW ?? 1920}:-2:flags=lanczos,fps=30`, "-c:v", "libx264", "-preset", "slow", "-crf", String(clip.crf ?? 21),
    "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], { encoding: "utf8" });
  const secs = frames[frames.length - 1][1] - frames[0][1];
  console.log(`${r.status === 0 ? "ok  " : "FAIL"}  ${out}  ${secs.toFixed(1)} s, ${frames.length} frames (${(frames.length / secs).toFixed(0)} fps captured)${r.stderr ? "\n" + r.stderr : ""}`);
  for (const p of problems) console.log("   " + p);
  rmSync(dir, { recursive: true, force: true });
}
await browser.close();
