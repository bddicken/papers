// Headless screenshots of the running app, for checking the UI.
//   bun tools/shot.mjs out.png [--url http://localhost:4610/] [--w 1600 --h 1000] [--theme dark|light]
//                              [--eval "js to run in page"] [--wait ms] [--click x,y] [--move x,y] [--down] [--up] [--hover css] [--wheel x,y,delta] [--snap file] [--browser webkit]
import { chromium, webkit } from "playwright";

const args = process.argv.slice(2);
const out = args[0] ?? "shot.png";
const opt = (name, def) => {
  const i = args.indexOf("--" + name);
  return i >= 0 ? args[i + 1] : def;
};
const all = (name) => args.flatMap((a, i) => (a === "--" + name ? [args[i + 1]] : []));
// --browser webkit runs the same engine as Safari
const browser =
  opt("browser", "chromium") === "webkit"
    ? await webkit.launch()
    : await chromium.launch({ args: ["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist", "--enable-unsafe-swiftshader"] });
const page = await browser.newPage({
  viewport: { width: Number(opt("w", 1600)), height: Number(opt("h", 1000)) },
  deviceScaleFactor: Number(opt("dpr", 2)),
  colorScheme: opt("theme", "dark"),
});
const logs = [];
page.on("console", (m) => logs.push(`[${m.type()}] ${m.text()}`));
page.on("pageerror", (e) => logs.push(`[pageerror] ${e.message}`));
await page.goto(opt("url", "http://localhost:4610/"), { waitUntil: "networkidle" });
await page.waitForTimeout(Number(opt("settle", 900)));
// steps run in the order given
for (let i = 1; i < args.length; i++) {
  const a = args[i], v = args[i + 1];
  if (a === "--eval") { const r = await page.evaluate(v); if (r !== undefined) console.log("eval:", JSON.stringify(r)); }
  else if (a === "--wait") await page.waitForTimeout(Number(v));
  else if (a === "--click") { const [x, y] = v.split(",").map(Number); await page.mouse.click(x, y); }
  else if (a === "--move") { const [x, y] = v.split(",").map(Number); await page.mouse.move(x, y, { steps: 6 }); }
  else if (a === "--down") await page.mouse.down();
  else if (a === "--up") await page.mouse.up();
  else if (a === "--hover") await page.hover(v);
  else if (a === "--wheel") { const [x, y, d] = v.split(",").map(Number); await page.mouse.move(x, y); for (let k = 0; k < 10; k++) { await page.mouse.wheel(0, d / 10); await page.waitForTimeout(16); } }
  else if (a === "--type") await page.keyboard.type(v, { delay: 20 });
  else if (a === "--press") await page.keyboard.press(v);
  else if (a === "--snap") { await page.waitForTimeout(400); await page.screenshot({ path: v }); }
}
await page.waitForTimeout(Number(opt("final", 700)));
await page.screenshot({ path: out });
if (logs.length) console.log(logs.slice(0, 30).join("\n"));
await browser.close();
