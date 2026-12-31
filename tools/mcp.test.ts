import { afterEach, expect, spyOn, test } from "bun:test";
import { Database } from "bun:sqlite";
import { mkdirSync, mkdtempSync, renameSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createCorpusStore } from "../server/corpus";

const roots: string[] = [];
const children = new Set<Bun.Subprocess>();
afterEach(async () => {
  for (const child of children) {
    if (child.exitCode === null) child.kill();
    await child.exited;
  }
  children.clear();
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true });
});

function buildDir() {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "papers mcp "));
  roots.push(dir);
  return dir;
}

async function* lines(stream: ReadableStream<Uint8Array>) {
  let pending = "";
  const decoder = new TextDecoder();
  for await (const chunk of stream) {
    pending += decoder.decode(chunk, { stream: true });
    const parts = pending.split("\n");
    pending = parts.pop()!;
    yield* parts;
  }
  expect(pending + decoder.decode()).toBe("");
}

function client(build: string) {
  const child = Bun.spawn([process.execPath, "server/mcp.ts"], {
    cwd: join(import.meta.dir, ".."), stdin: "pipe", stdout: "pipe", stderr: "inherit",
    env: { ...process.env, PAPERS_BUILD: build, PAPERS_MAP: "cs" },
  });
  children.add(child);
  const stdout = lines(child.stdout);
  let id = 0;
  function send(line: string) {
    child.stdin.write(line + "\n");
    child.stdin.flush();
  }
  async function receive() {
    const line = await stdout.next();
    if (line.done) throw new Error(`Unexpected EOF: ${await child.exited}`);
    return JSON.parse(line.value);
  }
  async function read(expected: string | number | null) {
    const response = await receive();
    expect(response).toMatchObject({ jsonrpc: "2.0", id: expected });
    return response;
  }
  function request(method: string, params?: unknown) {
    send(JSON.stringify({ jsonrpc: "2.0", id: ++id, method, params }));
    return read(id);
  }
  async function call(name: string, args = {}) {
    const { result } = await request("tools/call", { name, arguments: args });
    expect(result.isError).toBeUndefined();
    expect(result.content[0].type).toBe("text");
    const payload = JSON.parse(result.content[0].text);
    if (name !== "list_maps") expect(payload.map).toBe("cs");
    return payload;
  }
  async function close(signal = false) {
    if (signal) child.kill("SIGTERM");
    else child.stdin.end();
    expect((await stdout.next()).done).toBe(true);
    expect(await child.exited).toBe(0);
    children.delete(child);
  }
  return { send, receive, read, request, call, close, stdin: child.stdin };
}

test("stdio stays available before installation and recovers from protocol errors", async () => {
  const build = buildDir();
  const rpc = client(build);
  for (const version of ["2025-06-18", "2025-03-26", "2024-11-05", "future"]) {
    expect((await rpc.request("initialize", { protocolVersion: version })).result).toMatchObject({
      protocolVersion: version === "future" ? "2025-06-18" : version,
      serverInfo: { name: "papers", version: "0.1.0" }, capabilities: { tools: {} },
    });
  }
  for (const method of ["notifications/initialized", "notifications/cancelled"]) rpc.send(JSON.stringify({ jsonrpc: "2.0", method }));
  expect((await rpc.request("ping")).result).toEqual({});
  const { tools } = (await rpc.request("tools/list")).result;
  expect(tools).toHaveLength(8);
  for (const tool of tools) {
    expect(tool.inputSchema.type).toBe("object");
    for (const key of ["anyOf", "oneOf", "allOf"]) expect(tool.inputSchema).not.toHaveProperty(key);
    if (tool.name === "get_paper") expect(tool.description).toContain("Provide one of pid, doi, or openalex_id.");
    expect(tool.annotations).toEqual({ readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false });
  }
  rpc.send("{");
  expect((await rpc.read(null)).error.code).toBe(-32700);
  rpc.send("[]");
  expect((await rpc.read(null)).error.code).toBe(-32600);
  expect((await rpc.request("missing")).error.code).toBe(-32601);
  expect((await rpc.request("tools/call", { name: "search_papers", arguments: { query: 1 } })).error.code).toBe(-32602);
  expect(await rpc.call("list_maps")).toEqual({ default: null, maps: [], hint: `No maps found under ${build}. Run ./setup.sh --prebuilt cs to install computer science.` });
  const { result } = await rpc.request("tools/call", { name: "search_papers", arguments: { query: "attention" } });
  expect(result.isError).toBe(true);
  expect(result.content[0].text).toContain("./setup.sh");
  await rpc.close();
});

test("stdio filters batch notifications and preserves valid request IDs on protocol errors", async () => {
  const rpc = client(buildDir());
  const notice = { jsonrpc: "2.0", method: "notifications/initialized" };
  rpc.send(JSON.stringify([notice, { ...notice, method: "notifications/cancelled" }]));
  rpc.send(JSON.stringify([notice, { ...notice, method: "ping", id: 0 }, { ...notice, id: "not-a-notice" },
    { jsonrpc: "1.0", id: "legacy", method: "ping" }, { ...notice, id: null }, { ...notice, id: 4, method: "ping", params: [] }]));
  expect(await rpc.receive()).toMatchObject([
    { jsonrpc: "2.0", id: 0, result: {} }, { jsonrpc: "2.0", id: "not-a-notice", error: { code: -32601 } },
    { jsonrpc: "2.0", id: "legacy", error: { code: -32600 } }, { jsonrpc: "2.0", id: null, error: { code: -32600 } },
    { jsonrpc: "2.0", id: 4, error: { code: -32602 } },
  ]);
  await rpc.close();
});

test("stdio splits only on LF and accepts blank lines, Unicode separators and EOF without LF", async () => {
  const rpc = client(fixture().build);
  rpc.send("\r\n  \n\t");
  expect(ids((await rpc.call("search_papers", { query: "Attention\u2028Is\u2029All" })).results)).toEqual([0]);
  rpc.stdin.write('{"jsonrpc":"2.0","method":"ping","id":"last"}');
  rpc.stdin.end();
  expect((await rpc.read("last")).result).toEqual({});
  await rpc.close();
});

test("SIGTERM shuts down cleanly while stdin is open", async () => {
  const rpc = client(fixture().build);
  await rpc.call("get_paper", { pid: 0 });
  await rpc.close(true);
});

function installLinks(dir: string, url: string) {
  const file = join(dir, "next.sqlite");
  const db = new Database(file);
  db.run("create table links(oa integer primary key, url text, is_open int)");
  db.run("insert into links values (1000, ?, 1), (1001, 'https://journal.example/article', 0), (1002, 'javascript:alert(1)', 1)", [url]);
  db.close();
  renameSync(file, join(dir, "links.sqlite"));
}

function fixture(tiles = false) {
  const build = buildDir();
  const dir = join(build, "cs", "serve");
  mkdirSync(dir, { recursive: true });
  const write = (name: string, data: string | Uint8Array | Uint16Array | Uint32Array | Float64Array) => writeFileSync(join(dir, name), data);
  const titles = [
    "Attention Is All You Need", "Réseaux de neurones", "Attention for Vision", "Deep Sequence Models",
    "Statistical Learning", "Neural Translation", "Context Models", "Attention for Video",
  ];
  const years = [2017, 1990, 2020, 2008, 2001, 2007, 2006, 2023];
  const cites = [5000, 4000, 3000, 900, 800, 700, 600, 0];
  const half = [5, 18, 4, 2, 1, 2, 7, 255];
  const recent = [80, 70, 240, 10, 10, 10, 30, 0];
  const areas = [0, 1, 0, 1, 1, 0, 0, 0];
  // 0 -> 2 is a deliberately misdated edge. 2 and 7 co-cite 0 and 6.
  const refs = [[1, 2, 3], [], [0, 6], [1], [1], [1, 3], [1], [0, 2, 6]];
  const cited = refs.map((_, target) => refs.flatMap((row, p) => row.includes(target) ? [p] : []));
  function offsets(rows: number[][]) {
    const index = [0];
    for (const row of rows) index.push(index[index.length - 1] + row.length);
    return new Uint32Array(index);
  }
  for (const [key, rows] of Object.entries({ refs, cites: cited })) {
    write(`${key}.idx`, offsets(rows));
    write(`${key}.dat`, new Uint32Array(rows.flat()));
  }
  const histYears = [[2018, 2020], [1991], [2021], [2009], [2002], [2007, 2008], [2007], []];
  write("hist.idx", offsets(histYears));
  write("hist.yr", new Uint16Array(histYears.flat()));
  write("hist.n", new Uint32Array([1000, 4000, 4000, 3000, 900, 800, 100, 600, 600]));

  write("year.u16", new Uint16Array(years));
  write("cites.u32", new Uint32Array(cites));
  write("area.u8", new Uint8Array(areas));
  write("half.u8", new Uint8Array(half));
  write("recent.u8", new Uint8Array(recent));
  write("meta.json", JSON.stringify({
    name: "cs", label: "Computer Science", short: "CS", papers: 8, edges: refs.flat().length, citations: 15000,
    t0: 1, y0: 1980, lastYear: 2025, source: "OpenAlex fixture",
    groups: [{ id: 0, key: "ai", name: "Machine Learning" }, { id: 1, key: "stats", name: "Statistics" }],
    areas: [{ id: 0, key: "nlp", group: 0, name: "Language" }, { id: 1, key: "ml", group: 1, name: "Models" }],
    lenses: { cites: { max: 4 } },
  }));
  if (tiles) {
    write("x.f64", new Float64Array(8).fill(0.5));
    write("y.f64", new Float64Array(8).fill(0.25));
    write("bands.json", "{}");
    write("tileindex.bin", new Uint8Array([42]));
    mkdirSync(join(dir, "lens/cites"), { recursive: true });
    write("lens/cites/lvl.u8", new Uint8Array(8).fill(3));
    write("lens/cites/tileindex.bin", new Uint8Array([24]));
  }
  const db = new Database(join(dir, "papers.sqlite"));
  db.exec(`create table papers(
    pid integer primary key, oa integer, doi text, title text, authors text, n_authors int,
    venue text, year int, date text, type text, topic int, area int, cites int,
    n_refs int, fwci real, year_listed int, adopted int, x real, y real, lvl int, half int, recent int, peak int);
    create table topics(topic integer primary key, name text, area int, subfield text);
    insert into topics values (1, 'Neural networks', 0, 'AI');`);
  for (const [pid, title] of titles.entries()) {
    const authors = pid === 0 ? "Ashish Vaswani; Noam Shazeer; Niki Parmar; Jakob Uszkoreit" : "Émilie García";
    db.run(`insert into papers values (?, ?, ?, ?, ?, ?, 'Journal', ?, null, ?, 1, ?, ?, ?, 1.5, null, 0, 0.5, 0.25, 1, ?, ?, 2020)`,
      [pid, 1000 + pid, `10.1000/work${pid}`, title, authors, pid ? 1 : 4, years[pid], pid === 4 ? "book" : "article",
        areas[pid], cites[pid], refs[pid].length, half[pid], recent[pid]]);
  }
  db.exec(`create virtual table fts using fts5(title, authors, content='papers', content_rowid='pid',
    tokenize="unicode61 remove_diacritics 2", prefix='2 3 4', detail=column);
    insert into fts(rowid, title, authors) select pid, title, authors from papers;`);
  db.close();
  installLinks(dir, "https://open.example/paper.pdf");
  return { build, dir };
}

const ids = (items: { pid: number }[]) => items.map((p) => p.pid);

test("store retries partial installations and retires rebuilt maps only after the poll interval", async () => {
  const { build, dir } = fixture();
  const store = createCorpusStore({ buildDir: build, defaultMap: "absent", loadTiles: false });
  const now = Date.now();
  const clock = spyOn(Date, "now").mockReturnValue(now);
  try {
    expect(store.defaultMapName()).toBe("cs");
    const counts = join(dir, "hist.n");
    renameSync(counts, counts + ".tmp");
    await expect(store.get()!).rejects.toThrow();
    renameSync(counts + ".tmp", counts);
    const first = await store.get();
    expect(first?.X.length).toBe(0);
    expect(first?.Y.length).toBe(0);
    expect(first?.bandsGz).toBeNull();
    expect(first?.tileIndex).toBeNull();
    utimesSync(join(dir, "meta.json"), 1, 1);
    clock.mockReturnValue(now + 2000);
    expect(await store.get()).toBe(first);
    clock.mockReturnValue(now + 2001);
    const replacement = await store.get();
    expect(replacement).not.toBe(first);
    expect(first?.sparseHist(0)).toEqual({ year: [2018, 2020], n: [1000, 4000] });
    expect(replacement?.lookupByOpenAlex(1000)).toBe(0);
  } finally {
    clock.mockRestore();
    await store.closeAll();
  }
});

test("list_maps needs only metadata and survives damaged corpus files", async () => {
  const { build, dir } = fixture();
  rmSync(join(dir, "cites.u32"));
  rmSync(join(dir, "papers.sqlite"));
  const rpc = client(build);
  const listed = await rpc.call("list_maps");
  expect(listed.details.papers).toBe(8);
  writeFileSync(join(dir, "meta.json"), "{");
  const damaged = await rpc.call("list_maps");
  expect(damaged.maps).toEqual(listed.maps);
  expect(damaged.details).toBeNull();
  expect(damaged.details_error).toContain("cs");
  await rpc.close();
  const fresh = client(build);
  expect(await fresh.call("list_maps")).toMatchObject({ default: "cs", details: null, details_error: expect.stringContaining("cs") });
  await fresh.close();
});

test("corpus retries a repaired links database on the same inode and refuses truncated CSR data", async () => {
  const { build, dir } = fixture();
  const db = new Database(join(dir, "links.sqlite"));
  const store = createCorpusStore({ buildDir: build, loadTiles: false });
  try {
    const corpus = await store.get();
    db.run("alter table links rename to repairing");
    expect(corpus?.detail(0)?.location).toBeNull();
    db.run("alter table repairing rename to links");
    expect(corpus?.detail(0)?.location?.url).toBe("https://open.example/paper.pdf");
    writeFileSync(join(dir, "refs.dat"), new Uint32Array([1]));
    expect(() => corpus?.neighbors(0, "refs", 0, 3)).toThrow("Short CSR read");
  } finally {
    db.close();
    await store.closeAll();
  }
});

test("stdio searches without tiles, formats metadata and picks up atomic links replacements", async () => {
  const { build, dir } = fixture();
  const rpc = client(build);
  expect(await rpc.call("list_maps")).toMatchObject({ default: "cs", maps: [{ name: "cs", papers: 8 }], details: { y0: 1980, lastYear: 2025, source: "OpenAlex fixture" } });
  for (const query of ["reseaux garcia", "Réseaux García", "https://doi.org/10.1000/WORK1", "W1001", "https://openalex.org/W1001"]) {
    expect(ids((await rpc.call("search_papers", { query })).results)).toEqual([1]);
  }
  for (const doi of ["10.1000/work1", "doi:10.1000/work1", "doi.org/10.1000/work1", "https://doi.org/10.1000/work1",
    "http://dx.doi.org/10.1000/work1", "10.1000/WORK1", "10.1000%2Fwork%31"]) {
    expect(ids((await rpc.call("search_papers", { query: doi })).results)).toEqual([1]);
    expect((await rpc.call("get_paper", { doi })).pid).toBe(1);
  }
  const { results } = await rpc.call("search_papers", { query: "attention", limit: 1 });
  expect(results).toEqual([{
    pid: 0, title: "Attention Is All You Need", byline: "Ashish Vaswani, Noam Shazeer, Niki Parmar +1", year: 2017,
    venue: "Journal", cites: 5000, area: 0, area_name: "Language", group: 0, group_name: "Machine Learning",
    half_life_years: 5, recent_share: 0.314,
  }]);
  const p = await rpc.call("get_paper", { doi: "10.1000/WORK0", refs_limit: 1, cited_limit: 0 });
  expect(p).toMatchObject({ pid: 0, topic_name: "Neural networks", links: { open_access_url: "https://open.example/paper.pdf",
    doi_url: "https://doi.org/10.1000/work0", openalex_url: "https://openalex.org/W1000" }, history: { year: [2018, 2020], count: [1000, 4000] },
    refs: { total: 3, items: [{ pid: 1 }] }, cited: { total: 2, items: [] } });
  expect(p.links.scholar_url).toContain("scholar.google.com");
  expect(JSON.stringify(p)).not.toMatch(/"(x|y|lvl|points)":/);
  const source = await rpc.call("get_paper", { openalex_id: "W1001", include_history: false });
  expect(source.links.source_url).toBe("https://journal.example/article");
  expect(source.history).toBeUndefined();
  expect((await rpc.call("get_paper", { pid: 2 })).links.open_access_url).toBeNull();
  installLinks(dir, "https://doi.org/10.1000/work0");
  const changed = await rpc.call("get_paper", { pid: 0 });
  expect(changed.links.open_access_url).toBe(p.links.doi_url);
  expect(changed.links.items).toHaveLength(3);
  rmSync(join(dir, "links.sqlite"));
  expect((await rpc.call("get_paper", { pid: 0 })).links.open_access_url).toBeNull();
  await rpc.close();
});

test("stdio pages citations, follows monotone lineage, ranks related papers and returns sparse histories", async () => {
  const rpc = client(fixture().build);
  expect(await rpc.call("get_citations", { pid: 0, direction: "refs", offset: 1, limit: 1 })).toMatchObject({ total: 3, offset: 1, items: [{ pid: 2 }] });
  const cited = await rpc.call("get_citations", { pid: 0, direction: "cited" });
  expect(ids(cited.items)).toEqual([2, 7]);
  expect(cited.items[1].half_life_years).toBeNull();
  const tree = await rpc.call("get_lineage", { pid: 0 });
  expect(tree.root).toBe(0);
  expect(ids(tree.papers)).toEqual([0, 1, 2, 3, 7]);
  expect(tree.edges).toContainEqual({ citing: 3, cited: 1 });
  expect(tree.edges).toContainEqual({ citing: 7, cited: 2 });
  expect(tree.edges).not.toContainEqual({ citing: 0, cited: 2 });
  expect((await rpc.call("get_lineage", { pid: 0, back_depth: 0, forward_depth: 0 })).edges).toEqual([]);
  const both = await rpc.call("related_papers", { pids: [0, 0], limit: 2 });
  expect(both).toMatchObject({ mode: "both", sampled: true, sample_caps: {
    citing_per_seed: 400, refs_per_citing: 100, refs_per_seed: 200, citing_per_ref: 100,
  } });
  expect(both.items).toMatchObject([{ pid: 6, matched_seeds: 1, co_citations: 2, shared_refs: 1, score: 5 }, { pid: 2, co_citations: 1, shared_refs: 0, score: 2 }]);
  expect(ids((await rpc.call("related_papers", { pids: [0], mode: "cocitation" })).items)).toEqual([6, 2]);
  expect(ids((await rpc.call("related_papers", { pids: [0], mode: "coupling" })).items)).toEqual([5, 3, 4, 6, 7]);
  const multi = await rpc.call("related_papers", { pids: [0, 6] });
  expect(multi.items.find((p: { pid: number }) => p.pid === 2).matched_seeds).toBe(2);
  expect(ids(multi.items)).not.toContain(0);
  expect(ids(multi.items)).not.toContain(6);
  expect((await rpc.call("citation_history", { pids: [7, 0] })).items).toMatchObject([
    { pid: 7, history: { year: [], count: [] } }, { pid: 0, history: { year: [2018, 2020], count: [1000, 4000] } },
  ]);
  await rpc.close();
});

test("stdio discovery excludes books and early citations, and accepts group IDs, keys and names", async () => {
  const rpc = client(fixture().build);
  for (const [kind, expected] of Object.entries({ top: [0, 1, 2], hot: [2, 0, 1], enduring: [1], classic: [1], flash: [3] })) {
    const result = await rpc.call("discover_papers", { kind, limit: 3 });
    expect(ids(result.items)).toEqual(expected);
  }
  for (const group of [0, "0", "AI", "machine LEARNING"]) {
    const result = await rpc.call("discover_papers", { group, from_year: 2017, to_year: 2020 });
    expect(ids(result.items)).toEqual([0, 2]);
  }
  await rpc.close();
});

test("stdio distinguishes domain errors from invalid arguments and stays usable", async () => {
  const rpc = client(fixture().build);
  const invalid: [string, object, string][] = [
    ["list_maps", { map: "missing" }, "cs"], ["get_paper", { pid: 8 }, "0..7"], ["get_paper", { doi: "10.1000/absent" }, "not found"],
    ["citation_history", { pids: [-1] }, "0..7"], ["related_papers", { pids: [0, 8] }, "0..7"],
    ["discover_papers", { group: "missing" }, "Machine Learning"], ["discover_papers", { kind: "constructor" }, "flash"],
    ["get_citations", { pid: 0, direction: "wrong" }, "cited"], ["related_papers", { pids: [0], mode: "bad" }, "coupling"],
    ["get_lineage", { pid: 0, back_depth: -1 }, "0..5"], ["get_lineage", { pid: 0, forward_depth: 5 }, "0..4"],
    ["search_papers", { query: "vision", limit: 51 }, "1..50"], ["related_papers", { pids: [] }, "1..10"],
    ["related_papers", { pids: Array(11).fill(0) }, "1..10"], ["citation_history", { pids: Array(51).fill(0) }, "1..50"],
  ];
  for (const [name, args, hint] of invalid) {
    const { result } = await rpc.request("tools/call", { name, arguments: args });
    expect(result.isError).toBe(true);
    expect(result.content[0].text).toContain(hint);
  }
  for (const [name, args] of [
    ["missing", {}], ["get_paper", {}], ["get_paper", { pid: 0, include_history: 0 }], ["get_paper", { pid: 0.5 }],
    ["list_maps", { unexpected: true }], ["search_papers", { query: "   " }], ["citation_history", { pids: ["0"] }],
  ]) {
    expect((await rpc.request("tools/call", { name, arguments: args })).error.code).toBe(-32602);
  }
  expect((await rpc.call("get_paper", { pid: 0 })).pid).toBe(0);
  await rpc.close();
});

test("HTTP and stdio agree on the same map; HTTP retains drawing data, caching and dense histories", async () => {
  const { build } = fixture(true);
  const child = Bun.spawn([process.execPath, "server/index.ts"], {
    cwd: join(import.meta.dir, ".."), stdout: "pipe", stderr: "inherit",
    env: { ...process.env, PAPERS_BUILD: build, PAPERS_MAP: "cs", PORT: "0" },
  });
  children.add(child);
  const output = lines(child.stdout);
  expect((await output.next()).value).toMatch(/^map "cs": 8 papers, loaded in \d+ ms$/);
  const serving = String((await output.next()).value);
  expect(serving).toMatch(/^serving cs \(default: cs\) on http:\/\/localhost:\d+$/);
  const base = `http://127.0.0.1:${serving.split(":").pop()}`;
  async function api(path: string, age = 300) {
    const response = await fetch(`${base}/api/${path}`);
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe(`public, max-age=${age}`);
    expect(response.headers.get("content-type")).toBe("application/json; charset=utf-8");
    if (path !== "maps") expect(response.headers.get("server-timing")).toMatch(/^app;dur=/);
    return response.json();
  }
  const rpc = client(build);
  const { maps, details } = await rpc.call("list_maps");
  expect(await api("maps")).toEqual({ default: "cs", maps });
  expect(await api("meta")).toMatchObject(details);
  expect((await api("search?q=attention&limit=1", 60)).results[0]).toMatchObject({ pid: 0, x: 0.5, y: 0.25, lvl: 1 });
  const detail = await api("paper/0");
  expect(detail.paper.title).toBe((await rpc.call("get_paper", { pid: 0 })).title);
  expect(detail.refs.points.pid).toEqual([1, 2, 3]);
  expect(detail.hist).toEqual({ year: [2018, 2020], n: [1000, 4000] });
  expect((await api("paper/0?lens=cites")).paper.lvl).toBe(3);
  expect((await api("paper/0/lineage")).edges).toContainEqual([3, 1]);
  expect(await api("paper/0/refs?offset=1&limit=1")).toMatchObject({ total: 3, offset: 1, items: [{ pid: 2 }] });
  expect(await api("hist?pids=0,7,999", 3600)).toEqual({ 0: [2018, 1000, 0, 4000], 7: [] });
  expect(ids((await api("lists?kind=flash")).items)).toEqual([3]);
  expect((await fetch(`${base}/api/paper/999`)).status).toBe(404);
  expect((await fetch(`${base}/m/cs/tiles/index.bin`)).status).toBe(200);
  await rpc.close();
});
