"""Stage 3: bake everything the app serves, into data/build/<name>/serve/.

  refs.idx/.dat, cites.idx/.dat   citation graph as CSR (u32 offsets, u32 pids).
                                  Neighbour lists are sorted by pid, and pid is
                                  citation rank, so "top citing papers" is a prefix.
  hist.idx/.yr/.n                 citations received per year, per paper
  x.f64, y.f64, lvl.u8, cites.u32 per-paper arrays, indexed by pid
  tiles/L/X_Y.bin                 gzip'd quadtree tiles for the map (format below)
  papers.sqlite                   details + full-text search
  links.sqlite                    open copies and source pages, keyed by OpenAlex id
  meta.json, bands.json           areas, counts, extents

Tile pyramid: every paper lives in exactly one tile. A tile holds the (up to)
TILE_K most cited papers in its square that no ancestor tile already holds, so
drawing levels 0..L shows the most cited papers of whatever is on screen, and
zooming in reveals more. Tile bytes, little endian:

  u32 magic 'PTL2' | u16 count | u8 childMask | u8 level | u32 nEdges | u32 jsonLen
  u32 x[count], u32 y[count]            world position, 32-bit fixed point (a 16-bit
                                        offset inside the tile is not enough: the
                                        most cited papers sit in the coarsest tiles
                                        and must still be exact at the deepest zoom)
  u32 pid[count], u32 cites[count]
  u8 area[count], u8 half[count], u8 recent[count], u8 year[count]   (year - 1900)
  u32 ex[nEdges], u32 ey[nEdges]        cited paper's position, 32-bit fixed point world coords
  u16 esrc[nEdges], pad to 4, u8 elvl[nEdges], pad to 4
  utf8 JSON {"t": [titles], "a": [bylines]}
"""
import argparse
import gzip
import json
import shutil
import sqlite3
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from layout import T0, Y0, Y1
from links import build_links, mirror_files
from names import MAP_SHORT
from tileindex import write_index
from timetop import time_top

ROOT = Path(__file__).resolve().parent.parent
TILE_K = 512
MAX_LEVEL = 14
EDGES_PER_PAPER = 3
LAST_YEAR = 2026
MAGIC = 0x324C5450


def log(msg, t0=[time.time()]):
    print(f"[{time.time() - t0[0]:7.1f}s] {msg}", flush=True)


# ---------------------------------------------------------------- graph ----
def build_csr(out, serve, N):
    e = pq.read_table(out / "edges.parquet")
    src = e["src"].to_numpy().astype(np.uint32)
    dst = e["dst"].to_numpy().astype(np.uint32)
    del e
    # duplicates are possible when a paper lists the same reference twice
    key = np.unique(src.astype(np.uint64) << np.uint64(32) | dst.astype(np.uint64))
    src = (key >> np.uint64(32)).astype(np.uint32)
    dst = (key & np.uint64(0xFFFFFFFF)).astype(np.uint32)
    del key
    E = len(src)

    def write(name, a, b):
        # rows grouped by a, neighbours b ascending (a, b already sorted that way)
        idx = np.zeros(N + 1, dtype=np.uint32)
        np.cumsum(np.bincount(a, minlength=N), out=idx[1:])
        idx.tofile(serve / f"{name}.idx")
        b.tofile(serve / f"{name}.dat")
        return idx

    refs_idx = write("refs", src, dst)
    refs_dat = dst
    o = np.lexsort((src, dst))
    write("cites", dst[o], src[o])
    indeg = np.bincount(dst, minlength=N)
    del o
    log(f"csr: {E:,} edges")
    return refs_idx, refs_dat, indeg


# -------------------------------------------------------------- metrics ----
def build_hist(out, serve, N, year):
    """Citations per year + three numbers describing the shape of that curve."""
    h = pq.read_table(out / "hist.parquet")
    hp = h["pid"].to_numpy().astype(np.int64)
    hy = h["year"].to_numpy().astype(np.int64)
    hn = h["n"].to_numpy().astype(np.int64)
    del h
    o = np.lexsort((hy, hp))
    hp, hy, hn = hp[o], hy[o], hn[o]
    idx = np.zeros(N + 1, dtype=np.uint32)
    np.cumsum(np.bincount(hp, minlength=N), out=idx[1:])
    idx.tofile(serve / "hist.idx")
    hy.astype(np.uint16).tofile(serve / "hist.yr")
    hn.astype(np.uint32).tofile(serve / "hist.n")

    total = np.bincount(hp, weights=hn, minlength=N)
    age = np.maximum(hy - year[hp], 0)
    # half-life: years after publication by which half of all citations had arrived
    cum = np.cumsum(hn)
    base = np.r_[0, cum][idx[:-1].astype(np.int64)][hp]       # cumulative before this paper's rows
    within = cum - base
    reached = within * 2 >= total[hp]
    first = np.full(N, 255, dtype=np.int64)
    rows = np.flatnonzero(reached)
    # first row per paper where the cumulative count crosses half
    fp, fi = np.unique(hp[rows], return_index=True)
    first[fp] = age[rows[fi]]
    half = np.clip(first, 0, 255).astype(np.uint8)
    # still-cited: share of citations that arrived in the last three years
    rec = np.bincount(hp, weights=hn * (hy >= LAST_YEAR - 2), minlength=N)
    recent = np.where(total > 0, np.round(255 * rec / np.maximum(total, 1)), 0).astype(np.uint8)
    # peak: years from publication to the busiest citation year
    peak = np.full(N, 255, dtype=np.int64)
    o2 = np.lexsort((-hn, hp))
    pp, pi = np.unique(hp[o2], return_index=True)
    peak[pp] = age[o2[pi]]
    peak = np.clip(peak, 0, 255).astype(np.uint8)
    log("hist + curve metrics")
    return half, recent, peak, total.astype(np.int64)


# ---------------------------------------------------------------- tiles ----
def assign_levels(xi, yi, prio=None):
    """Tile level of every paper. `prio` ranks the papers (0 = first into a tile);
    by default that is the pid, which is citation order."""
    if prio is not None:
        perm = np.argsort(prio, kind="stable")
        level = np.empty(len(xi), dtype=np.uint8)
        level[perm] = assign_levels(xi[perm], yi[perm])
        return level
    N = len(xi)
    level = np.full(N, 255, dtype=np.uint8)
    remaining = np.arange(N, dtype=np.int64)          # ascending pid == descending citations
    for L in range(MAX_LEVEL + 1):
        if len(remaining) == 0:
            break
        sh = np.uint64(32 - L)
        cx = (xi[remaining].astype(np.uint64) >> sh).astype(np.int64) if L else np.zeros(len(remaining), np.int64)
        cy = (yi[remaining].astype(np.uint64) >> sh).astype(np.int64) if L else np.zeros(len(remaining), np.int64)
        key = (cx << L) | cy
        o = np.argsort(key, kind="stable")
        ks = key[o]
        starts = np.flatnonzero(np.r_[True, ks[1:] != ks[:-1]])
        pos = np.arange(len(o)) - np.repeat(starts, np.diff(np.r_[starts, len(o)]))
        take = (pos < TILE_K) if L < MAX_LEVEL else np.ones(len(o), bool)
        level[remaining[o[take]]] = L
        remaining = np.sort(remaining[o[~take]])
        log(f"  level {L}: {int(take.sum()):,} papers in {len(starts):,} tiles, {len(remaining):,} left")
    return level


def build_tiles(out, serve, xi, yi, level, cites, area, half, recent, yr8, refs_idx, refs_dat, titles, bylines, prio=None):
    """Write serve/tiles and serve/tileindex.bin. Papers inside a tile are in
    `prio` order (default: pid, i.e. most cited first)."""
    tiles_dir = serve / "tiles"
    if tiles_dir.exists():
        shutil.rmtree(tiles_dir)
    N = len(xi)
    maxL = int(level.max())
    # which tiles exist, per level
    per_level = []
    for L in range(maxL + 1):
        p = np.flatnonzero(level == L)
        if prio is not None:
            p = p[np.argsort(prio[p], kind="stable")]
        sh = np.uint64(32 - L)
        cx = (xi[p].astype(np.uint64) >> sh).astype(np.int64) if L else np.zeros(len(p), np.int64)
        cy = (yi[p].astype(np.uint64) >> sh).astype(np.int64) if L else np.zeros(len(p), np.int64)
        key = (cx << L) | cy
        o = np.argsort(key, kind="stable")
        per_level.append((p[o], key[o]))
    exists = [set(np.unique(k).tolist()) for _, k in per_level]
    # tileindex.bin lists every tile that exists, so the client never has to
    # probe for one, and how many papers lie in and under each: see tileindex.py
    tiles_dir.mkdir(parents=True)
    write_index(serve / "tileindex.bin", [np.unique(k, return_counts=True) for _, k in per_level])

    n_tiles = n_edges = n_bytes = 0
    manifest = []

    def encode(L, key, p):
        cx, cy = key >> L, key & ((1 << L) - 1)
        mask = 0
        if L < maxL:
            nxt = exists[L + 1]
            for i in range(4):
                ck = ((2 * cx + (i & 1)) << (L + 1)) | (2 * cy + (i >> 1))
                if ck in nxt:
                    mask |= 1 << i
        n = len(p)
        # ambient edges: each paper's most cited references
        a = refs_idx[p].astype(np.int64)
        cnt = np.minimum(refs_idx[p + 1].astype(np.int64) - a, EDGES_PER_PAPER)
        esrc = np.repeat(np.arange(n, dtype=np.uint16), cnt)
        offs = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        tgt = refs_dat[np.repeat(a, cnt) + offs].astype(np.int64)
        ne = len(tgt)
        parts = [struct.pack("<IHBBII", MAGIC, n, mask, L, ne, 0),
                 xi[p].tobytes(), yi[p].tobytes(), p.astype(np.uint32).tobytes(),
                 cites[p].astype(np.uint32).tobytes(), area[p].tobytes(), half[p].tobytes(),
                 recent[p].tobytes(), yr8[p].tobytes(),
                 xi[tgt].tobytes(), yi[tgt].tobytes(),
                 esrc.tobytes(), b"\0" * ((-2 * ne) % 4),
                 level[tgt].tobytes(), b"\0" * ((-ne) % 4)]
        tp = pa.array(p)
        js = json.dumps({"t": titles.take(tp).to_pylist(), "a": bylines.take(tp).to_pylist()},
                        ensure_ascii=False, separators=(",", ":")).encode()
        parts[0] = struct.pack("<IHBBII", MAGIC, n, mask, L, ne, len(js))
        parts.append(js)
        blob = gzip.compress(b"".join(parts), compresslevel=6, mtime=0)
        d = tiles_dir / str(L)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{cx}_{cy}.bin").write_bytes(blob)
        return n, ne, len(blob)

    with ThreadPoolExecutor(8) as pool:
        for L, (p, key) in enumerate(per_level):
            starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
            ends = np.r_[starts[1:], len(p)]
            jobs = [(L, int(key[s]), p[s:e]) for s, e in zip(starts, ends)]
            for n, ne, nb in pool.map(lambda j: encode(*j), jobs):
                n_tiles += 1; n_edges += ne; n_bytes += nb
            log(f"  wrote level {L}: {len(jobs):,} tiles")
    log(f"tiles: {n_tiles:,} files, {n_bytes/1e6:.0f} MB gzipped, {n_edges:,} ambient edges")
    return n_tiles, maxL


def tile_strings(out):
    with duckdb.connect() as con:
        rows = con.read_parquet(str(out / "papers.parquet")).query("papers", """
          select title,
                 array_to_string(authors[1:3], ', ') ||
                   case when n_authors > 3 then ' +' || (n_authors - 3) else '' end as byline
          from papers order by pid""").to_arrow_table()
        return rows["title"].combine_chunks(), rows["byline"].combine_chunks()


# --------------------------------------------------------------- sqlite ----
def build_sqlite(out, serve, x, yn, level, half, recent, peak):
    path = serve / "papers.sqlite"
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.executescript("""
      pragma page_size=8192; pragma journal_mode=off; pragma synchronous=off;
      pragma cache_size=-400000; pragma locking_mode=exclusive;
      create table papers(
        pid integer primary key, oa integer, doi text, title text, authors text, n_authors int,
        venue text, year int, date text, type text, topic int, area int, cites int,
        n_refs int, fwci real, year_listed int, adopted int, x real, y real, lvl int, half int, recent int, peak int);
      create table topics(topic integer primary key, name text, area int, subfield text);
    """)
    con = duckdb.connect()
    rdr = con.read_parquet(str(out / "papers.parquet")).query("papers", """
      select pid, id, doi, title, array_to_string(authors, '; ') as authors, n_authors, venue, year,
             strftime(date, '%Y-%m-%d') as date, type, topic, area, cites, n_refs, fwci,
             year_listed, adopted::int as adopted
      from papers order by pid""").arrow(100_000)
    n = 0
    for batch in rdr:
        cols = [c.to_pylist() for c in batch.columns]
        a, b = n, n + batch.num_rows
        cols += [x[a:b].tolist(), yn[a:b].tolist(), level[a:b].tolist(),
                 half[a:b].tolist(), recent[a:b].tolist(), peak[a:b].tolist()]
        db.executemany("insert into papers values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", zip(*cols))
        n = b
        if n % 2_000_000 < 100_000:
            log(f"  sqlite rows {n:,}")
    wk = duckdb.connect(str(out / "work.duckdb"), read_only=True)
    db.executemany("insert into topics values (?,?,?,?)", wk.execute(
        "select t.topic, t.name, a.area, t.subfield_name from topics t join topic_area a using (topic)").fetchall())
    wk.close()
    db.commit()
    log("  building full-text index")
    db.executescript("""
      create virtual table fts using fts5(title, authors, content='papers', content_rowid='pid',
        tokenize="unicode61 remove_diacritics 2", prefix='2 3 4', detail=column);
      insert into fts(rowid, title, authors) select pid, title, authors from papers;
      insert into fts(fts) values('optimize');
      create index papers_oa on papers(oa);
      create index papers_doi on papers(doi) where doi is not null;
      analyze;
    """)
    db.commit()
    db.close()
    log(f"papers.sqlite: {path.stat().st_size/1e9:.2f} GB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs")
    ap.add_argument("--skip-sqlite", action="store_true")
    ap.add_argument("--skip-tiles", action="store_true")
    args = ap.parse_args()
    out = ROOT / "data" / "build" / args.name
    live = out / "serve"
    # A full bake is written next to the live directory and swapped in at the
    # end, so a running server keeps a consistent map until it is restarted.
    # Partial bakes (--skip-*) patch the live directory in place.
    partial = args.skip_sqlite or args.skip_tiles
    serve = live if partial else out / "serve.new"
    if not partial and serve.exists():
        shutil.rmtree(serve)
    serve.mkdir(parents=True, exist_ok=True)

    lay = np.load(out / "layout.npz")
    x = lay["x"]
    N = len(x)
    yn = np.clip(lay["yw"], 0, 1 - 1e-12)      # world y: warped time, see layout.T0
    xi = np.minimum(x * 4294967296.0, 4294967295.0).astype(np.uint32)
    yi = np.minimum(yn * 4294967296.0, 4294967295.0).astype(np.uint32)
    x.astype(np.float64).tofile(serve / "x.f64")
    yn.astype(np.float64).tofile(serve / "y.f64")

    tb = pq.read_table(out / "papers.parquet", columns=["year", "area", "cites"])
    year = tb["year"].to_numpy().astype(np.int64)
    area = tb["area"].to_numpy().astype(np.uint8)
    cites = tb["cites"].to_numpy().astype(np.uint32)
    del tb
    cites.tofile(serve / "cites.u32")
    year.astype(np.uint16).tofile(serve / "year.u16")
    area.tofile(serve / "area.u8")

    refs_idx, refs_dat, indeg = build_csr(out, serve, N)
    half, recent, peak, total = build_hist(out, serve, N, year)

    half.tofile(serve / "half.u8")
    recent.tofile(serve / "recent.u8")

    log("assigning levels")
    level = assign_levels(xi, yi)
    level.tofile(serve / "lvl.u8")

    n_tiles = maxL = None
    if not args.skip_tiles:
        titles, bylines = tile_strings(out)
        log("strings loaded; writing tiles")
        yr8 = np.clip(year - 1900, 0, 255).astype(np.uint8)
        n_tiles, maxL = build_tiles(out, serve, xi, yi, level, cites, area, half, recent, yr8,
                                    refs_idx, refs_dat, titles, bylines)
        del titles, bylines

    bands = json.loads((out / "bands.json").read_text())
    (serve / "bands.json").write_text(json.dumps(bands, separators=(",", ":")))
    manifest = ROOT / "data" / "raw" / "manifest.json"
    date = json.loads(manifest.read_text()).get("date") if manifest.is_file() else None
    meta = {
        "name": args.name, "papers": int(N), "edges": int(len(refs_dat)),
        "citations": int(total.sum()), "y0": Y0, "y1": Y1, "t0": T0, "tileK": TILE_K,
        "maxLevel": int(level.max()), "tiles": n_tiles, "lastYear": LAST_YEAR,
        "source": f"OpenAlex snapshot {date} (CC0)" if date else "OpenAlex (CC0)",
        "built": time.strftime("%Y-%m-%d %H:%M"),
        "label": bands.get("label", args.name),
        "short": MAP_SHORT.get(args.name, bands.get("label", args.name)),   # its name in the menu of maps
        "groups": bands["groups"],
        "areas": sorted(({"id": a["id"], "key": a["key"], "name": a["name"], "group": a["group"]}
                         for a in bands["areas"]), key=lambda a: a["id"]),
        "yearCounts": np.bincount(np.clip(year - Y0, 0, Y1 - Y0), minlength=Y1 - Y0 + 1).tolist(),
        "timeTop": time_top(yn, cites),   # the most cited paper of each slice of the time axis: dots are sized against it
    }
    (serve / "meta.json").write_text(json.dumps(meta, separators=(",", ":")))

    if not args.skip_sqlite:
        build_sqlite(out, serve, x, yn, level, half, recent, peak)
        files = mirror_files(ROOT / "data" / "raw")
        if files:
            build_links(serve, files)
        else:
            log("no complete link mirror, using DOI and search links (see pipeline/links.py)")
    if not partial:
        old = out / "serve.old"
        if old.exists():
            shutil.rmtree(old)
        if live.exists():
            live.rename(old)
        serve.rename(live)
        shutil.rmtree(old, ignore_errors=True)
    log("done")


if __name__ == "__main__":
    main()
