import { Database } from "bun:sqlite";
import { closeSync, existsSync, openSync, readdirSync, readFileSync, readSync, statSync } from "node:fs";
import { join } from "node:path";
import { LENS_IDS, lensX } from "../web/src/map/lens";

export interface MapSummary {
  name: string;
  label: string;
  short: string;
  papers: number | null; // Unknown when MCP can only identify a damaged map by its directory.
}

interface Metadata extends Omit<MapSummary, "short"> {
  papers: number;
  edges: number;
  citations: number;
  y0: number;
  lastYear: number;
  source: string;
  groups: { id: number; key: string; name: string }[];
  areas: { id: number; key: string; name: string; group: number }[];
  lenses?: Record<string, { max: number }>;
}

interface PaperRow {
  pid: number;
  title: string;
  authors: string | null;
  n_authors: number;
  venue: string | null;
  year: number;
  cites: number;
  area: number;
  x: number;
  y: number;
  lvl: number;
}

export interface PaperBrief extends Omit<PaperRow, "authors"> {
  byline: string;
  half: number;
  recent: number;
}

export interface PaperDetailRecord extends Omit<PaperBrief, "byline"> {
  oa: number;
  doi: string | null;
  authors: string[];
  date: string | null;
  type: string;
  topic: number;
  topic_name: string | null;
  n_refs: number;
  fwci: number | null;
  year_listed: number | null;
  adopted: number;
  peak: number;
  location: { url: string; is_open: 0 | 1 } | null;
}

export interface RelatedPaper extends PaperBrief {
  co_citations: number;
  shared_refs: number;
  matched_seeds: number;
  score: number;
}

export interface CorpusOptions {
  log?: (msg: string) => void;
  loadTiles?: boolean;
}

export interface CorpusStoreOptions extends CorpusOptions {
  buildDir: string;
  defaultMap?: string;
}

/** Compressed-sparse-row file pair: `${name}.idx` (u32 offsets) + one or more data files. */
export class Csr {
  idx: Uint32Array;
  fds: number[];
  constructor(dir: string, idx: ArrayBuffer, files: string[]) {
    this.idx = new Uint32Array(idx);
    this.fds = [];
    try {
      for (const file of files) this.fds.push(openSync(join(dir, file), "r"));
    } catch (err) {
      this.close();
      throw err;
    }
  }
  close() {
    for (const fd of this.fds.splice(0)) closeSync(fd);
  }
  count(i: number) {
    return this.idx[i + 1] - this.idx[i];
  }
  /** rows [offset, offset+limit) of entry i from data file k, as raw little-endian bytes */
  read(i: number, k: number, bytesPer: number, offset = 0, limit = Infinity): Buffer {
    const start = this.idx[i] + offset;
    const n = Math.max(0, Math.min(this.idx[i + 1] - start, limit));
    const out = Buffer.allocUnsafe(n * bytesPer);
    if (n) {
      const bytesRead = readSync(this.fds[k], out, 0, out.length, start * bytesPer);
      if (bytesRead !== out.length) throw new Error(`Short CSR read: expected ${out.length} bytes, got ${bytesRead}`);
    }
    return out;
  }
  u32(i: number, offset = 0, limit = Infinity) {
    const b = this.read(i, 0, 4, offset, limit);
    return new Uint32Array(b.buffer, b.byteOffset, b.length / 4);
  }
}
export const norm = (s: string) =>
  s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

export const LISTS: Record<string, { title: string; blurb: string }> = {
  top: { title: "Most cited", blurb: "The landmarks: papers with the most citations of all time." },
  hot: { title: "Hot right now", blurb: "Most citations received in the last three years." },
  enduring: { title: "Slow burns", blurb: "Took 15 years or more to collect half of their citations, and kept going." },
  classic: { title: "Classics still in use", blurb: "At least 25 years old, with a quarter or more of all citations arriving in the last three years." },
  flash: { title: "Fast burns", blurb: "Collected half of their citations within three years, then faded." },
};

export const MAX_POINTS = 1500; // neighbours returned with coordinates, for drawing links
export const LIST = 30; // neighbours returned with titles, for the side panel

export const SAMPLE_CAPS = { citing_per_seed: 400, refs_per_citing: 100, refs_per_seed: 200, citing_per_ref: 100 };

function normalizeDoi(raw: string) {
  let text = raw.trim();
  try {
    text = decodeURIComponent(text);
  } catch {
    // A literal percent sign can also be part of a DOI.
  }
  return text.match(/\b10\.\d{4,9}\/\S+/i)?.[0].toLowerCase() ?? null;
}

/** One baked map: its arrays, graph files and database, and the queries over them. */
export async function openCorpus(name: string, DATA: string, opts: CorpusOptions = {}) {
  const handles: (Csr | Database)[] = [];
  try {
    return await loadCorpus(name, DATA, opts, handles);
  } catch (err) {
    // A partial installation may be retried on every request.
    for (const handle of handles) handle.close();
    throw err;
  }
}

async function loadCorpus(name: string, DATA: string, opts: CorpusOptions, handles: (Csr | Database)[]) {
  const t0 = performance.now();
  const buf = async (f: string) => await Bun.file(join(DATA, f)).arrayBuffer();
  const loadTiles = opts.loadTiles !== false;
  const X = loadTiles ? new Float64Array(await buf("x.f64")) : new Float64Array(0);
  const Y = loadTiles ? new Float64Array(await buf("y.f64")) : new Float64Array(0);
  const CITES = new Uint32Array(await buf("cites.u32"));
  const YEAR = new Uint16Array(await buf("year.u16"));
  const AREA = new Uint8Array(await buf("area.u8"));
  const HALF = new Uint8Array(await buf("half.u8"));
  const RECENT = new Uint8Array(await buf("recent.u8"));
  const N = CITES.length;
  const meta: Metadata = await Bun.file(join(DATA, "meta.json")).json();
  // other arrangements: x is computed, the tile level of each paper is stored
  const lenses = new Map<string, { max: number; lvl: Uint8Array; tileIndex: ArrayBuffer }>();
  for (const [id, cfg] of Object.entries(loadTiles ? meta.lenses ?? {} : {})) {
    const dir = join(DATA, "lens", id);
    if (!existsSync(join(dir, "lvl.u8")) || !existsSync(join(dir, "tileindex.bin"))) {
      delete meta.lenses?.[id];
      continue;
    }
    lenses.set(id, { max: cfg.max, lvl: new Uint8Array(await buf(`lens/${id}/lvl.u8`)), tileIndex: await buf(`lens/${id}/tileindex.bin`) });
  }
  /** Where a paper is in a lens: its x and its tile level (y never changes). */
  const place = (lens: string | null) => {
    const id = LENS_IDS.find((id) => id === lens);
    const l = lens ? lenses.get(lens) : undefined;
    if (!l || !id) return null;
    return {
      x: (p: number) => lensX(id, l.max, meta.lastYear + 1, { pid: p, cites: CITES[p], half: HALF[p], recent: RECENT[p], year: YEAR[p] }),
      lvl: (p: number) => l.lvl[p],
    };
  };
  const bandsGz = loadTiles ? Bun.gzipSync(new Uint8Array(await buf("bands.json"))) : null;
  const tileIndex = loadTiles ? await buf("tileindex.bin") : null;
  const refs = new Csr(DATA, await buf("refs.idx"), ["refs.dat"]);
  handles.push(refs);
  const cited = new Csr(DATA, await buf("cites.idx"), ["cites.dat"]);
  handles.push(cited);
  const hist = new Csr(DATA, await buf("hist.idx"), ["hist.yr", "hist.n"]);
  handles.push(hist);
  const db = new Database(join(DATA, "papers.sqlite"), { readonly: true });
  handles.push(db);
  db.run("pragma cache_size=-200000; pragma mmap_size=4000000000;");
  // links.py can add or atomically replace this optional file independently
  // of a bake. Only a selected paper needs it, so check it on detail requests.
  const linkFile = join(DATA, "links.sqlite");
  let linkInode: number | undefined;
  let links: Database | null = null;
  function readingLocation(oa: number) {
    try {
      const inode = statSync(linkFile, { throwIfNoEntry: false })?.ino;
      if (inode !== linkInode) {
        links?.close();
        links = null;
        linkInode = inode;
        if (inode !== undefined) links = new Database(linkFile, { readonly: true });
      }
      return links?.query<NonNullable<PaperDetailRecord["location"]>, [number]>("select url, is_open from links where oa = ?").get(oa) ?? null;
    } catch (err) {
      // Even if the file changed mid-request, DOI and search must still work.
      opts.log?.(`map "${name}": reading links unavailable ${err}`);
      links?.close();
      links = null;
      linkInode = undefined;
      return null;
    }
  }
  type DetailRow = Omit<PaperDetailRecord, "authors" | "location"> & Pick<PaperRow, "authors">;
  const qPaper = db.query<DetailRow, [number]>(
    `select p.pid, p.oa, p.doi, p.title, p.authors, p.n_authors, p.venue, p.year, p.date, p.type,
            p.topic, t.name as topic_name, p.area, p.cites, p.n_refs, p.fwci, p.year_listed, p.adopted, p.x, p.y, p.lvl,
            p.half, p.recent, p.peak
     from papers p left join topics t on t.topic = p.topic where p.pid = ?`,
  );
  const qFts = db.query<{ rowid: number }, [string, number]>("select rowid from fts where fts match ? limit ?");
  const qByDoi = db.query<{ pid: number }, [string]>("select pid from papers where doi = ? limit 5");
  const qByOa = db.query<{ pid: number }, [number]>("select pid from papers where oa = ? limit 1");
  function lookupByDoi(raw: string) {
    const doi = normalizeDoi(raw);
    return doi ? qByDoi.get(doi)?.pid ?? null : null;
  }
  const lookupByOpenAlex = (oa: number) => qByOa.get(oa)?.pid ?? null;

  const BRIEF = "pid, title, authors, n_authors, venue, year, cites, area, x, y, lvl";
  function briefs(pids: ArrayLike<number>, lens: string | null = null) {
    if (!pids.length) return [];
    const list = Array.from(pids, (p) => Number(p) | 0);
    const rows = db.query<PaperRow, []>(`select ${BRIEF} from papers where pid in (${list.join(",")})`).all();
    const by = new Map(rows.map((r) => [r.pid, r]));
    const at = place(lens);
    return list.map((p) => by.get(p)).filter((r) => r !== undefined).map((r) => {
      if (at) {
        r.x = at.x(r.pid);
        r.lvl = at.lvl(r.pid);
      }
      const { authors, ...paper } = r;
      const names = authors ? authors.split("; ") : [];
      const byline = names.slice(0, 3).join(", ") + (r.n_authors > 3 ? ` +${r.n_authors - 3}` : "");
      return { ...paper, half: HALF[r.pid], recent: RECENT[r.pid], byline };
    });
  }

  // ---- search -----------------------------------------------------------------
  function search(raw: string, limit: number, lens: string | null = null) {
    const q = raw.trim();
    if (!q) return [];
    // direct identifiers
    const doi = normalizeDoi(q);
    if (doi) {
      const hit = qByDoi.all(doi);
      if (hit.length) return briefs(hit.map((h) => h.pid), lens);
    }
    const oa = q.match(/^(?:https?:\/\/openalex\.org\/)?W(\d+)$/i);
    if (oa) {
      const pid = lookupByOpenAlex(Number(oa[1]));
      if (pid !== null) return briefs([pid], lens);
    }
    const words = norm(q).split(" ").filter(Boolean).slice(0, 12);
    if (!words.length) return [];
    const open = !/\s$/.test(raw); // still typing the last word
    const terms = words.map((w, i) => (i === words.length - 1 && open && w.length >= 2 ? `"${w}"*` : `"${w}"`));
    // rowid == citation rank, and FTS5 returns matches in rowid order, so the
    // first rows back are already the most cited matches: no sort needed.
    let ids = qFts.all(terms.join(" "), 60).map((r) => r.rowid);
    if (!ids.length && words.length > 2) {
      // forgive one stray word
      for (let skip = words.length - 1; skip >= 0 && !ids.length; skip--) {
        ids = qFts.all(terms.filter((_, i) => i !== skip).join(" "), 30).map((r) => r.rowid);
      }
    }
    const rows = briefs(ids, lens);
    const nq = words.join(" ");
    const score = (r: PaperBrief, i: number) => {
      const t = norm(r.title);
      let s = -i * 0.5; // citation order
      if (t === nq) s += 1000;
      else if (t.startsWith(nq)) s += 30;
      else if (t.includes(nq)) s += 12;
      return s;
    };
    return rows
      .map((r, i) => ({ score: score(r, i), paper: r }))
      .sort((a, b) => b.score - a.score)
      .slice(0, limit)
      .map((x) => x.paper);
  }

  // ---- paper detail -----------------------------------------------------------

  function points(pids: Uint32Array, lens: string | null = null) {
    const at = place(lens);
    const n = pids.length;
    const o = { pid: new Array(n), x: new Array(n), y: new Array(n), c: new Array(n), a: new Array(n), h: new Array(n), r: new Array(n), t: new Array(n) };
    for (let i = 0; i < n; i++) {
      const p = pids[i];
      o.pid[i] = p;
      o.x[i] = at ? at.x(p) : X[p];
      o.y[i] = Y[p];
      o.c[i] = CITES[p];
      o.a[i] = AREA[p];
      o.h[i] = HALF[p];
      o.r[i] = RECENT[p];
      o.t[i] = YEAR[p];
    }
    return o;
  }

  function detail(pid: number, lens: string | null = null): PaperDetailRecord | null {
    const p = qPaper.get(pid);
    if (!p) return null;
    const at = place(lens);
    if (at) {
      p.x = at.x(pid);
      p.lvl = at.lvl(pid);
    }
    return { ...p, authors: p.authors ? p.authors.split("; ") : [], location: readingLocation(p.oa) };
  }

  function sparseHist(pid: number) {
    const yr = hist.read(pid, 0, 2);
    const hn = hist.read(pid, 1, 4);
    const years = new Uint16Array(yr.buffer, yr.byteOffset, yr.length / 2);
    const counts = new Uint32Array(hn.buffer, hn.byteOffset, hn.length / 4);
    return { year: Array.from(years), n: Array.from(counts) };
  }

  function denseHist(pids: number[]) {
    const out: Record<number, number[]> = {};
    for (const pid of pids) {
      const { year: years, n: counts } = sparseHist(pid);
      if (!years.length) {
        out[pid] = [];
        continue;
      }
      const first = years[0];
      const dense = new Array(years[years.length - 1] - first + 2).fill(0);
      dense[0] = first;
      for (let i = 0; i < years.length; i++) dense[years[i] - first + 1] = counts[i];
      out[pid] = dense;
    }
    return out;
  }

  function neighbors(pid: number, kind: "refs" | "cited", offset: number, limit: number, lens: string | null = null) {
    const csr = kind === "refs" ? refs : cited;
    return { total: csr.count(pid), offset, items: briefs(csr.u32(pid, offset, limit), lens) };
  }

  function paper(pid: number, lens: string | null = null) {
    const p = detail(pid, lens);
    if (!p) return null;
    const r = refs.u32(pid, 0, MAX_POINTS);
    const c = cited.u32(pid, 0, MAX_POINTS);
    return {
      paper: p,
      hist: sparseHist(pid),
      refs: { total: refs.count(pid), points: points(r, lens), items: briefs(r.subarray(0, LIST), lens) },
      cited: { total: cited.count(pid), points: points(c, lens), items: briefs(c.subarray(0, LIST), lens) },
    };
  }

  // ---- lineage ------------------------------------------------------------------
  // Where a paper comes from and where it led: follow each paper's most cited
  // references back in time, and its most cited citing papers forward.
  function lineage(pid: number, lens: string | null = null, backDepth = 4, forwardDepth = 3) {
    const seen = new Set<number>([pid]);
    const edges: [number, number][] = []; // [citing, cited]
    const walk = (csr: Csr, depth: number, older: boolean) => {
      let frontier = [pid];
      for (let d = 0; d < depth && frontier.length; d++) {
        const fan = d === 0 ? 4 : 2;
        const next: number[] = [];
        for (const p of frontier) {
          let taken = 0;
          for (const q of csr.u32(p, 0, 16)) {
            if (taken >= fan) break;
            if (older ? YEAR[q] > YEAR[p] : YEAR[q] < YEAR[p]) continue; // keep time flowing one way
            if (q === pid) continue;
            edges.push(older ? [p, q] : [q, p]);
            taken++;
            if (!seen.has(q)) {
              seen.add(q);
              next.push(q);
            }
          }
        }
        frontier = next;
      }
    };
    walk(refs, backDepth, true);
    walk(cited, forwardDepth, false);
    seen.delete(pid);
    const ids = Uint32Array.from([...seen].sort((a, b) => a - b));
    return { points: points(ids, lens), items: briefs(ids, lens), edges };
  }

  function related(pids: number[], opts: { mode?: "both" | "cocitation" | "coupling"; limit?: number } = {}): RelatedPaper[] {
    const seeds = new Set(pids);
    if (!seeds.size || seeds.size > 10 || [...seeds].some((p) => !Number.isSafeInteger(p) || p < 0 || p >= N)) {
      throw new RangeError("Expected 1 to 10 valid seed PIDs");
    }
    type Candidate = Pick<RelatedPaper, "pid" | "co_citations" | "shared_refs" | "matched_seeds" | "score">;
    const candidates = new Map<number, Candidate & { lastSeed: number }>();
    function count(pid: number, seed: number, metric: "co_citations" | "shared_refs") {
      if (seeds.has(pid)) return;
      let row = candidates.get(pid);
      if (!row) {
        row = { pid, co_citations: 0, shared_refs: 0, matched_seeds: 0, score: 0, lastSeed: -1 };
        candidates.set(pid, row);
      }
      row[metric]++;
      row.score += metric === "co_citations" ? 2 : 1;
      // Both walks for one seed finish before the next seed starts.
      if (row.lastSeed !== seed) {
        row.lastSeed = seed;
        row.matched_seeds++;
      }
    }
    for (const seed of seeds) {
      if (opts.mode !== "coupling") {
        for (const c of cited.u32(seed, 0, SAMPLE_CAPS.citing_per_seed)) {
          for (const r of refs.u32(c, 0, SAMPLE_CAPS.refs_per_citing)) count(r, seed, "co_citations");
        }
      }
      if (opts.mode !== "cocitation") {
        for (const r of refs.u32(seed, 0, SAMPLE_CAPS.refs_per_seed)) {
          for (const c of cited.u32(r, 0, SAMPLE_CAPS.citing_per_ref)) count(c, seed, "shared_refs");
        }
      }
    }
    const limit = Math.min(50, Math.max(1, opts.limit ?? 15));
    const top = [...candidates.values()].sort((a, b) => b.score - a.score || a.pid - b.pid).slice(0, limit);
    return briefs(top.map((row) => row.pid)).map((paper) => {
      const { co_citations, shared_refs, matched_seeds, score } = candidates.get(paper.pid)!;
      return { ...paper, co_citations, shared_refs, matched_seeds, score };
    });
  }

  // ---- curated lists ----------------------------------------------------------
  // "Which papers matter here?" answered a few different ways. Each is one pass
  // over in-memory arrays in citation order, so the first matches are the answer.
  // Books and reference works among the well cited, for the lists where an
  // edition effect would be mistaken for a pattern (a textbook's citations stop
  // when its next edition appears, which looks exactly like a "fast burn").
  let wellCited = 0;
  while (wellCited < N && CITES[wellCited] >= 300) wellCited++;
  const BOOKISH = new Set<number>(
    db.query<{ pid: number }, [number]>("select pid from papers where pid < ? and type in ('book', 'book-chapter', 'book-review', 'monograph', 'other', 'reference-entry', 'dataset', 'report', 'dissertation')").all(wellCited).map((r) => r.pid),
  );
  /** Share of a paper's citations dated in or before its own publication year. A real
   *  paper starts near zero; a reprint filed under a later date starts at full speed. */
  const headStart = (pid: number) => {
    const { year: years, n: counts } = sparseHist(pid);
    let early = 0;
    let all = 0;
    for (let i = 0; i < years.length; i++) {
      all += counts[i];
      if (years[i] <= YEAR[pid]) early += counts[i];
    }
    return all ? early / all : 0;
  };
  const AREA_GROUP = new Uint8Array(256);
  for (const a of meta.areas) AREA_GROUP[a.id] = a.group;
  const listCache = new Map<string, number[]>();

  function list(kind: string, group: number | null, from: number, to: number, limit: number) {
    const key = `${kind}|${group}|${from}|${to}|${limit}`;
    let pids = listCache.get(key);
    if (!pids) {
      const last = meta.lastYear;
      const ok = (p: number) => (group === null || AREA_GROUP[AREA[p]] === group) && YEAR[p] >= from && YEAR[p] <= to;
      pids = [];
      if (kind === "hot") {
        // needs a real sort: score = citations in the last three years
        const cand: [number, number][] = [];
        for (let p = 0; p < N && CITES[p] >= 150; p++) if (ok(p)) cand.push([(CITES[p] * RECENT[p]) / 255, p]);
        cand.sort((a, b) => b[0] - a[0]);
        pids = cand.slice(0, limit).map((c) => c[1]);
      } else {
        const test: Record<string, (p: number) => boolean> = {
          top: () => true,
          enduring: (p) => HALF[p] >= 15 && HALF[p] !== 255,
          classic: (p) => last - YEAR[p] >= 25 && RECENT[p] >= 64,
          flash: (p) => HALF[p] <= 3 && last - YEAR[p] >= 12 && RECENT[p] <= 20 && CITES[p] >= 300 && !BOOKISH.has(p) && headStart(p) < 0.12,
        };
        const t = test[kind] ?? test.top;
        for (let p = 0; p < N && pids.length < limit && CITES[p] >= 20; p++) if (ok(p) && t(p)) pids.push(p);
      }
      if (listCache.size > 500) listCache.clear();
      listCache.set(key, pids);
    }
    return pids;
  }

  opts.log?.(`map "${name}": ${N.toLocaleString()} papers, loaded in ${(performance.now() - t0).toFixed(0)} ms`);
  const close = () => {
    links?.close();
    links = null;
    for (const handle of handles.splice(0)) handle.close();
  };
  return {
    name, DATA, N, X, Y, meta, refs, cited, hist, briefs, search, paper, detail, lineage, list,
    sparseHist, denseHist, neighbors, lookupByDoi, lookupByOpenAlex, related, bandsGz, tileIndex, lenses, place, points, close,
  };
}
export type Corpus = Awaited<ReturnType<typeof openCorpus>>;

export function createCorpusStore(opts: CorpusStoreOptions) {
  const { buildDir: BUILD } = opts;
  const available = new Map<string, Omit<MapSummary, "name"> & { dir: string }>();
  function readMeta(name: string): Metadata {
    const entry = available.get(name);
    if (!entry) throw new Error(`Unknown map: ${name}`);
    return JSON.parse(readFileSync(join(entry.dir, "meta.json"), "utf8"));
  }
  function scan() {
    const previous = new Map(available);
    available.clear();
    for (const name of existsSync(BUILD) ? readdirSync(BUILD) : []) {
      const dir = join(BUILD, name, "serve");
      if (opts.loadTiles !== false && (!existsSync(join(dir, "papers.sqlite")) || !existsSync(join(dir, "meta.json")))) continue;
      try {
        const m = JSON.parse(readFileSync(join(dir, "meta.json"), "utf8"));
        if (m.label && m.t0) available.set(name, { dir, label: m.label, short: m.short ?? m.label, papers: m.papers }); // skips builds in an older format
      } catch {
        // Keep a map discoverable during an interrupted install, even at cold start.
        if (opts.loadTiles !== false || !existsSync(dir)) continue;
        const last = previous.get(name);
        if (last || existsSync(join(dir, "meta.json")) || existsSync(join(dir, "papers.sqlite"))) {
          available.set(name, last ?? { dir, label: name, short: name, papers: null });
        }
      }
    }
  }
  scan();
  function defaultMapName(): string | null {
    if (opts.defaultMap && available.has(opts.defaultMap)) return opts.defaultMap;
    return available.has("cs") ? "cs" : available.keys().next().value ?? null;
  }
  function listMaps(preferred: string | null = defaultMapName()): MapSummary[] {
    const maps = [...available].map(([name, a]) => ({ name, label: a.label, short: a.short, papers: a.papers }));
    if (!preferred) return maps;
    return maps.sort((a, b) => Number(b.name === preferred) - Number(a.name === preferred) || a.label.localeCompare(b.label));
  }

  const retiring = new Map<Promise<Corpus>, ReturnType<typeof setTimeout> | null>();
  // Maps are loaded on first use and kept. A map rebuilt on disk (bake.py swaps
  // the whole serve directory in at once) is noticed by its meta.json changing
  // and loaded afresh, so the arrays in memory never disagree with the tiles.
  const open = new Map<string, { corpus: Promise<Corpus>; stamp: number; checked: number }>();
  const stampOf = (dir: string) => {
    try {
      return statSync(join(dir, "meta.json")).mtimeMs;
    } catch {
      return 0;
    }
  };
  function get(requested?: string): Promise<Corpus> | null {
    if (!available.size) scan();
    const name = requested ?? defaultMapName();
    if (!name) return null;
    let a = available.get(name);
    if (!a) {
      scan(); // perhaps it was built after the server started
      a = available.get(name);
      if (!a) return null;
    }
    const now = Date.now();
    let o = open.get(name);
    if (o && now - o.checked > 2000) {
      o.checked = now;
      const stamp = stampOf(a.dir);
      if (stamp && stamp !== o.stamp) {
        const old = o.corpus;
        retiring.set(old, null);
        old.then((c) => {
          if (!retiring.has(old)) return;
          retiring.set(old, setTimeout(() => {
            retiring.delete(old);
            c.close();
          }, 30_000));
        }).catch(() => retiring.delete(old));
        scan();
        o = undefined;
      }
    }
    if (!o) {
      const dir = a.dir;
      const stamp = stampOf(dir);
      const p = openCorpus(name, dir, opts);
      p.catch(() => {
        if (open.get(name)?.corpus === p) open.delete(name);
      });
      o = { corpus: p, stamp, checked: now };
      open.set(name, o);
    }
    return o.corpus;
  }
  async function closeAll() {
    const loading = [...open.values()].map(({ corpus }) => corpus);
    open.clear();
    for (const [old, timer] of retiring) {
      if (timer) clearTimeout(timer);
      loading.push(old);
    }
    retiring.clear();
    await Promise.allSettled(loading.map(async (corpus) => (await corpus).close()));
  }
  return { buildDir: BUILD, scan, listMaps, readMeta, defaultMapName, get, closeAll };
}
export type CorpusStore = ReturnType<typeof createCorpusStore>;
