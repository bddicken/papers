// Papers map server: static map tiles + a small JSON API over the baked data.
//
//   bun server/index.ts                 serves every map under data/build/*/serve
//   PORT=4600 PAPERS_MAP=cs bun server/index.ts      (PAPERS_MAP picks the default map)
//
// Everything heavy was precomputed by pipeline/bake.py. Here the per-paper
// arrays are held in memory, neighbour lists are read straight out of the CSR
// files by offset, and text search is an FTS5 query.
//
// Routes:  /api/maps                         which maps exist
//          /m/<map>/api/... , /m/<map>/tiles/...   one map
//          /api/... , /tiles/...             the default map
//
// A map can be arranged in other ways than by field ("lenses", see
// pipeline/lenses.py). Each has its own tiles under /lens/<id>/tiles/..., and
// every API route that returns positions takes ?lens=<id>.
import { join, normalize, resolve } from "node:path";
import { createCorpusStore, LISTS, type Corpus } from "./corpus";

const ROOT = resolve(import.meta.dir, "..");
const BUILD = process.env.PAPERS_BUILD ?? join(ROOT, "data/build");
const WEB = join(ROOT, "web/dist");
const PORT = Number(process.env.PORT ?? 4600);

const store = createCorpusStore({ buildDir: BUILD, defaultMap: process.env.PAPERS_MAP, log: console.log });
const DEFAULT = store.defaultMapName();
if (!DEFAULT) {
  console.error(`No maps found under ${BUILD}.`);
  if (process.env.PAPERS_BUILD) console.error("Check PAPERS_BUILD or unset it to use data/build.");
  console.error("Run ./setup.sh --prebuilt for the finished maps or ./setup.sh to build computer science from OpenAlex. See README.md for disk requirements.");
  process.exit(1);
}
await store.get(DEFAULT);

// ---- http -------------------------------------------------------------------
const gz = (req: Request) => (req.headers.get("accept-encoding") ?? "").includes("gzip");
function json(req: Request, data: unknown, cache = "public, max-age=300") {
  const body = JSON.stringify(data);
  const headers: Record<string, string> = { "content-type": "application/json; charset=utf-8", "cache-control": cache };
  if (body.length > 1400 && gz(req)) {
    headers["content-encoding"] = "gzip";
    return new Response(Bun.gzipSync(Buffer.from(body), { level: 4 }), { headers });
  }
  return new Response(body, { headers });
}
const notFound = () => new Response("not found", { status: 404 });
const TILE = /^\/tiles\/(\d{1,2})\/(\d{1,6})_(\d{1,6})\.bin$/;
const MAPPED = /^\/m\/([a-z0-9_-]{1,40})(\/.*)$/;
const LENS = /^\/lens\/([a-z]{1,12})(\/tiles\/.*)$/;
const server = Bun.serve({
  port: PORT,
  idleTimeout: 30,
  async fetch(req) {
    const url = new URL(req.url);
    let path = url.pathname;
    if (path === "/api/maps") {
      store.scan();
      return json(req, { default: DEFAULT, maps: store.listMaps(DEFAULT) });
    }
    let name = DEFAULT;
    const mapped = MAPPED.exec(path);
    if (mapped) {
      name = mapped[1];
      path = mapped[2];
    }
    if (path.startsWith("/tiles/") || path.startsWith("/api/") || path.startsWith("/lens/")) {
      let c: Corpus | null;
      try {
        c = await store.get(name);
      } catch {
        return new Response("this map is not available right now", { status: 503 });
      }
      if (!c) return notFound();
      // tiles of another arrangement live in their own directory
      let tileDir = join(c.DATA, "tiles");
      let tileIndex = c.tileIndex;
      const lensed = LENS.exec(path);
      if (lensed) {
        const l = c.lenses.get(lensed[1]);
        if (!l) return notFound();
        tileDir = join(c.DATA, "lens", lensed[1], "tiles");
        tileIndex = l.tileIndex;
        path = lensed[2];
      } else if (path.startsWith("/lens/")) return notFound();
      if (path === "/tiles/index.bin")
        return new Response(tileIndex, { headers: { "content-type": "application/octet-stream", "cache-control": "public, max-age=300" } });
      const tile = TILE.exec(path);
      if (tile) {
        const f = Bun.file(join(tileDir, tile[1], `${tile[2]}_${tile[3]}.bin`));
        if (!(await f.exists())) return notFound();
        return new Response(f, {
          headers: { "content-type": "application/octet-stream", "content-encoding": "gzip", "cache-control": "public, max-age=86400" },
        });
      }
      if (path.startsWith("/tiles/")) return notFound();
      if (path === "/api/fieldx" && req.method === "POST") {
        // Where papers sit in the field arrangement: u32 paper ids in, f32 world x out,
        // in the same order. The tiles of the other arrangements do not carry it, and
        // papers travelling between an arrangement and the field map need both ends.
        const body = await req.arrayBuffer();
        if (body.byteLength % 4 || body.byteLength > 4 * 200_000) return new Response("bad request", { status: 400 });
        const ids = new Uint32Array(body);
        const out = new Float32Array(ids.length);
        for (let i = 0; i < ids.length; i++) out[i] = ids[i] < c.N ? c.X[ids[i]] : 0;
        return new Response(out, { headers: { "content-type": "application/octet-stream", "cache-control": "no-store" } });
      }
      const t = performance.now();
      const res = api(c, req, url, path);
      res.headers.set("server-timing", `app;dur=${(performance.now() - t).toFixed(1)}`);
      return res;
    }
    if (mapped) return notFound();
    // built web app (in development Vite serves this and proxies /api, /tiles and /m here)
    const rel = normalize(path).replace(/^(\.\.[/\\])+/, "");
    let f = Bun.file(join(WEB, rel === "/" ? "index.html" : rel));
    if (!(await f.exists())) f = Bun.file(join(WEB, "index.html"));
    if (!(await f.exists())) return new Response("web app not built: run `bun run build` in web/", { status: 404 });
    const immutable = rel.startsWith("/assets/");
    return new Response(f, { headers: { "cache-control": immutable ? "public, max-age=31536000, immutable" : "no-cache" } });
  },
});

function api(c: Corpus, req: Request, url: URL, path: string): Response {
  const { N, meta, refs, cited, briefs, search, paper, lineage, list } = c;
  const lq = url.searchParams.get("lens");
  const lens = lq && c.lenses.has(lq) ? lq : null; // anything else is the main arrangement
  if (path === "/api/meta") return json(req, meta);
  if (path === "/api/bands")
    return new Response(c.bandsGz, {
      headers: { "content-type": "application/json", "content-encoding": "gzip", "cache-control": "public, max-age=3600" },
    });
  if (path === "/api/search") {
    const limit = Math.min(Number(url.searchParams.get("limit") ?? 12) || 12, 50);
    return json(req, { results: search(url.searchParams.get("q") ?? "", limit, lens) }, "public, max-age=60");
  }
  let m = /^\/api\/paper\/(\d+)$/.exec(path);
  if (m) {
    const pid = Number(m[1]);
    if (pid >= N) return notFound();
    const p = paper(pid, lens);
    return p ? json(req, p) : notFound();
  }
  m = /^\/api\/paper\/(\d+)\/peek$/.exec(path);
  if (m) {
    // a paper's most cited references and citing papers, for the hover preview: where each is and how it is drawn
    const pid = Number(m[1]);
    if (pid >= N) return notFound();
    return json(req, { refs: c.points(refs.u32(pid, 0, 30), lens), cited: c.points(cited.u32(pid, 0, 60), lens) }, "public, max-age=3600");
  }
  m = /^\/api\/paper\/(\d+)\/lineage$/.exec(path);
  if (m) {
    const pid = Number(m[1]);
    if (pid >= N) return notFound();
    return json(req, lineage(pid, lens));
  }
  m = /^\/api\/paper\/(\d+)\/(refs|cited)$/.exec(path);
  if (m) {
    const pid = Number(m[1]);
    if (pid >= N) return notFound();
    const offset = Math.max(0, Number(url.searchParams.get("offset") ?? 0) | 0);
    const limit = Math.min(100, Math.max(1, Number(url.searchParams.get("limit") ?? 30) | 0));
    return json(req, c.neighbors(pid, m[2] === "refs" ? "refs" : "cited", offset, limit, lens));
  }
  if (path === "/api/hist") {
    // citation histories for several papers at once: { pid: [firstYear, n, n, n, ...] }
    const ids = (url.searchParams.get("pids") ?? "")
      .split(",")
      .filter((x) => /^\d{1,9}$/.test(x))
      .map(Number)
      .filter((n) => n < N)
      .slice(0, 300);
    return json(req, c.denseHist(ids), "public, max-age=3600");
  }
  if (path === "/api/lists") {
    // every parameter is pinned to a small set of values, so the result cache stays small
    const k = url.searchParams.get("kind") ?? "top";
    const kind = k in LISTS ? k : "top";
    const g = url.searchParams.get("group");
    const group = g !== null && /^\d{1,3}$/.test(g) && meta.groups.some((x) => x.id === Number(g)) ? Number(g) : null;
    const yr = (v: string | null, d: number) => (v !== null && /^\d{4}$/.test(v) ? Math.min(meta.lastYear, Math.max(meta.y0, Number(v))) : d);
    const from = yr(url.searchParams.get("from"), meta.y0);
    const to = yr(url.searchParams.get("to"), meta.lastYear);
    const limit = Math.min(100, Math.max(1, Number(url.searchParams.get("limit") ?? 30) | 0));
    return json(req, { kinds: LISTS, kind, items: briefs(list(kind, group, from, to, limit), lens) });
  }
  if (path === "/api/papers") {
    const ids = (url.searchParams.get("pids") ?? "")
      .split(",")
      .filter((x) => /^\d{1,9}$/.test(x))
      .map(Number)
      .filter((n) => n < N)
      .slice(0, 200);
    return json(req, { items: briefs(ids, lens) });
  }
  return notFound();
}

console.log(`serving ${store.listMaps(null).map((m) => m.name).join(", ")} (default: ${DEFAULT}) on http://localhost:${server.port}`);
