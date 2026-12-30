"""Integrity check of a baked map: do the files the server reads agree with each other?

    .venv/bin/python pipeline/check.py [--name cs]

Checks array lengths, that the graph files are well formed and symmetric, that
citation histories add up to the citation counts, that every paper is in exactly
one tile and the tile index matches the files on disk (for the main map and for
each lens), and that the search database is in citation order. Exits non-zero on any failure.
"""
import argparse
import gzip
import json
import sqlite3
import struct
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent


def read_index(path):
    """tileindex.bin ('PTI2', see tileindex.py): per level, the tiles' keys and the papers in and under each"""
    with open(path, "rb") as f:
        magic, levels = struct.unpack("<II", f.read(8))
        assert magic == 0x32495450, f"{path}: not a 'PTI2' tile index (run pipeline/tileindex.py --name <map>)"
        keys, under = [], []
        for _ in range(levels):
            (n,) = struct.unpack("<I", f.read(4))
            keys.append(np.frombuffer(f.read(4 * n), dtype=np.uint32))
            under.append(np.frombuffer(f.read(4 * n), dtype=np.uint32).astype(np.int64))
    return keys, under


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs")
    ap.add_argument("--tiles", type=int, default=0, help="how many tile files to decode (0 = all)")
    args = ap.parse_args()
    d = ROOT / "data" / "build" / args.name / "serve"
    meta = json.loads((d / "meta.json").read_text())
    N = meta["papers"]
    bad = []

    def check(ok, msg):
        print(("ok    " if ok else "FAIL  ") + msg)
        if not ok:
            bad.append(msg)

    # ---- per-paper arrays ----
    arr = {n: np.fromfile(d / n, dtype=t) for n, t in [
        ("x.f64", np.float64), ("y.f64", np.float64), ("cites.u32", np.uint32), ("year.u16", np.uint16),
        ("area.u8", np.uint8), ("lvl.u8", np.uint8), ("half.u8", np.uint8), ("recent.u8", np.uint8)]}
    check(all(len(a) == N for a in arr.values()), f"per-paper arrays all have {N:,} entries")
    x, y, cites = arr["x.f64"], arr["y.f64"], arr["cites.u32"]
    check(bool((x >= 0).all() and (x < 1).all() and (y >= 0).all() and (y < 1).all()), "positions lie inside the unit square")
    check(bool((np.diff(cites.astype(np.int64)) <= 0).all()), "papers are in citation order (pid 0 is the most cited)")
    # Empty areas are omitted from the layout. The remaining ids can have gaps.
    check(set(np.unique(arr["area.u8"])) <= {area["id"] for area in meta["areas"]},
          "every paper's area is defined in meta.json")
    yr = arr["year.u16"]
    check(bool((yr >= meta["y0"]).all() and (yr <= meta["lastYear"]).all()), f"years within {meta['y0']}..{meta['lastYear']}")

    # ---- graph ----
    ridx = np.fromfile(d / "refs.idx", dtype=np.uint32)
    cidx = np.fromfile(d / "cites.idx", dtype=np.uint32)
    rdat = np.fromfile(d / "refs.dat", dtype=np.uint32)
    cdat = np.fromfile(d / "cites.dat", dtype=np.uint32)
    E = len(rdat)
    check(len(ridx) == N + 1 and len(cidx) == N + 1 and ridx[-1] == E and cidx[-1] == len(cdat) == E,
          f"graph files are consistent ({E:,} citations each way)")
    check(bool((np.diff(ridx.astype(np.int64)) >= 0).all() and (np.diff(cidx.astype(np.int64)) >= 0).all()), "graph offsets never decrease")
    check(E == 0 or (int(rdat.max()) < N and int(cdat.max()) < N), "every citation points at a paper on the map")
    # same multiset of edges in both directions: compare in-degree from refs with the cites index
    indeg = np.bincount(rdat, minlength=N)
    check(bool((indeg == np.diff(cidx.astype(np.int64))).all()), "cited-by lists mirror the reference lists")
    check(bool((indeg <= cites).mean() > 0.999), "on-map citations never exceed a paper's total citations (99.9%+)")

    # ---- histories ----
    hidx = np.fromfile(d / "hist.idx", dtype=np.uint32)
    hn = np.fromfile(d / "hist.n", dtype=np.uint32)
    hy = np.fromfile(d / "hist.yr", dtype=np.uint16)
    check(len(hidx) == N + 1 and hidx[-1] == len(hn) == len(hy), "history files are consistent")
    tot = np.add.reduceat(np.r_[hn.astype(np.int64), 0], hidx[:-1].astype(np.int64)) * (np.diff(hidx.astype(np.int64)) > 0)
    check(bool((tot == cites).all()), "yearly histories add up to the citation count for every paper")

    # ---- tiles ----
    keys, under = read_index(d / "tileindex.bin")
    files = sorted((d / "tiles").glob("*/*.bin"))
    check(sum(len(k) for k in keys) == len(files) == meta["tiles"],
          f"tile index lists exactly the {len(files):,} tile files on disk")
    check(int(under[0].sum()) == N, "tile index counts every paper once (papers under the top tile = papers on the map)")
    sample = files if not args.tiles or args.tiles >= len(files) else [
        files[i] for i in np.linspace(0, len(files) - 1, args.tiles).astype(int)]
    seen = np.zeros(N, dtype=np.uint8)
    ok_fmt = ok_pos = ok_sort = True
    n_pts = 0
    for fpath in sample:
        b = gzip.decompress(fpath.read_bytes())
        mg, n, mask, L, ne, jl = struct.unpack_from("<IHBBII", b, 0)
        ok_fmt &= mg == 0x324C5450 and L == int(fpath.parent.name)
        tx, ty = map(int, fpath.stem.split("_"))
        xi = np.frombuffer(b, dtype=np.uint32, count=n, offset=16)
        yi = np.frombuffer(b, dtype=np.uint32, count=n, offset=16 + 4 * n)
        pid = np.frombuffer(b, dtype=np.uint32, count=n, offset=16 + 8 * n)
        c = np.frombuffer(b, dtype=np.uint32, count=n, offset=16 + 12 * n)
        ok_pos &= bool(((xi >> np.uint32(32 - L) if L else xi * 0) == tx).all() and ((yi >> np.uint32(32 - L) if L else yi * 0) == ty).all())
        ok_sort &= bool((np.diff(pid.astype(np.int64)) > 0).all() and (c == cites[pid]).all())
        np.add.at(seen, pid, 1)
        n_pts += n
        js = json.loads(b[len(b) - jl:])
        ok_fmt &= len(js["t"]) == n and len(js["a"]) == n
    check(ok_fmt, f"{len(sample):,} tiles decode, with a title for every paper")
    check(ok_pos, "every paper lies inside the tile that holds it")
    check(ok_sort, "papers inside a tile are in citation order and carry the right count")
    if not args.tiles:
        check(n_pts == N and bool((seen == 1).all()), "every paper is in exactly one tile")
    else:
        check(int(seen.max()) <= 1, "no paper appears in two of the sampled tiles")

    # ---- lenses: the other arrangements (pipeline/lenses.py) ----
    if meta.get("lenses"):
        import lenses as lz
        yr8 = np.clip(yr.astype(np.int64) - 1900, 0, 255).astype(np.float64)
        life = np.maximum(meta["lastYear"] + 1 - (1900 + yr8), 1.0)
        c64, h64, r64 = cites.astype(np.float64), arr["half.u8"].astype(np.float64), arr["recent.u8"].astype(np.float64)
        jit = lz.jitter(N)
    for lens, cfg in meta.get("lenses", {}).items():
        ld = d / "lens" / lens
        lvl = np.fromfile(ld / "lvl.u8", dtype=np.uint8)
        u = lz.lens_u(lens, c64, h64, r64, life, jit, cfg["max"])
        want = np.minimum(np.clip(lz.LENS_L + (lz.LENS_R - lz.LENS_L) * u, 0, 1 - 1e-12) * 4294967296.0, 4294967295.0).astype(np.uint32)
        lkeys, lunder = read_index(ld / "tileindex.bin")
        n_keys = sum(len(k) for k in lkeys)
        files = sorted((ld / "tiles").glob("*/*.bin"))
        check(len(lvl) == N and n_keys == len(files) == cfg["tiles"], f"lens {lens}: index lists exactly the {len(files):,} tile files on disk")
        check(int(lunder[0].sum()) == N, f"lens {lens}: tile index counts every paper once")
        sample = files if not args.tiles or args.tiles >= len(files) else [
            files[i] for i in np.linspace(0, len(files) - 1, args.tiles).astype(int)]
        seen = np.zeros(N, dtype=np.uint8)
        ok = True
        n_pts = 0
        for fpath in sample:
            b = gzip.decompress(fpath.read_bytes())
            mg, n, mask, L, ne, jl = struct.unpack_from("<IHBBII", b, 0)
            tx, ty = map(int, fpath.stem.split("_"))
            xi = np.frombuffer(b, dtype=np.uint32, count=n, offset=16)
            yi = np.frombuffer(b, dtype=np.uint32, count=n, offset=16 + 4 * n)
            pid = np.frombuffer(b, dtype=np.uint32, count=n, offset=16 + 8 * n)
            ok &= mg == 0x324C5450 and L == int(fpath.parent.name) and bool((lvl[pid] == L).all())
            ok &= bool((xi == want[pid]).all())       # where the formula says, so the app can compute it too
            ok &= bool(((xi >> np.uint32(32 - L) if L else xi * 0) == tx).all() and ((yi >> np.uint32(32 - L) if L else yi * 0) == ty).all())
            if cfg.get("masked"):
                ok &= bool((np.diff(xi.astype(np.int64)) <= 0).all())   # rightmost paper first
            np.add.at(seen, pid, 1)
            n_pts += n
        check(ok, f"lens {lens}: {len(sample):,} tiles decode, every paper where the lens formula puts it")
        if not args.tiles:
            check(n_pts == N and bool((seen == 1).all()), f"lens {lens}: every paper is in exactly one tile")
        else:
            check(int(seen.max()) <= 1, f"lens {lens}: no paper appears in two of the sampled tiles")

    # ---- database ----
    db = sqlite3.connect((d / "papers.sqlite").as_uri() + "?mode=ro", uri=True)
    n_db, n_fts = db.execute("select (select count(*) from papers), (select count(*) from fts)").fetchone()
    check(n_db == N == n_fts, f"database and search index both have {N:,} papers")
    if (d / "links.sqlite").exists():
        db.execute("attach database ? as reading", ((d / "links.sqlite").as_uri() + "?mode=ro",))
        n_links, n_open, invalid = db.execute("""
            select count(*), coalesce(sum(l.is_open), 0),
                   count(*) filter (where p.oa is null or l.is_open not in (0, 1)
                                    or not (l.url like 'https://%/_%' or l.url like 'http://%/_%'
                                            or l.url like 'https://%?_%' or l.url like 'http://%?_%'))
            from reading.links l left join papers p on p.oa = l.oa""").fetchone()
        check(not invalid and n_links <= N,
              f"{n_links:,} reading links belong to papers on this map ({n_open:,} open copies)")
        gaps = db.execute("""
            select count(*) from papers p left join reading.links l on l.oa = p.oa
            where (p.doi is null or p.doi = '') and l.oa is null""").fetchone()[0]
    else:
        gaps = db.execute("select count(*) from papers where doi is null or doi = ''").fetchone()[0]
    print(f"info  {N - gaps:,} entries with a DOI or source link, {gaps:,} with search and metadata only")
    rows = db.execute("select pid, cites, x, y from papers where pid in (0, ?, ?, ?)", (N // 3, N // 2, N - 1)).fetchall()
    check(all(c == cites[p] and abs(px - x[p]) < 1e-12 and abs(py - y[p]) < 1e-12 for p, c, px, py in rows),
          "database rows match the arrays")
    top = db.execute("select title from papers where pid = 0").fetchone()[0]
    hit = db.execute("select rowid from fts where fts match ? limit 1",
                     (" ".join('"%s"' % w for w in "".join(ch if ch.isalnum() else " " for ch in top).split()[:6]),)).fetchone()
    check(hit is not None and hit[0] == 0, f'searching for the top paper finds it first ("{top[:50]}")')

    print(f"\n{args.name}: " + ("all checks passed" if not bad else f"{len(bad)} check(s) FAILED"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
