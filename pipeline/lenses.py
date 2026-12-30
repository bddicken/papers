"""Stage 4: bake the other arrangements of a map ("lenses").

    .venv/bin/python pipeline/lenses.py --name cs

The main map puts papers side by side by field. A lens keeps every paper at its
date (the vertical axis never changes) and moves it sideways to mean something
else:

  cites   citations, all time (log scale)          most cited on the right
  now     citations in the last three years (log)  most cited lately on the right
  life    how far into its life a paper was when half of its citations had arrived:
          early bursts on the left, papers still rising on the right

A lens position is a pure function of numbers the app already has for every
paper (citations, half-life, recent share, pid), so nothing but a tile pyramid
and the tile level of each paper is stored:

  serve/lens/<id>/tiles, tileindex.bin, lvl.u8      and  "lenses" in meta.json

The same formulas live in web/src/map/lens.ts (used by the browser and the
server). Keep the two in step.

In `cites` and `now` the horizontal position *is* the importance of a paper, so
a tile takes the rightmost papers of its square first, and the app draws a row
only as far left as its tiles are complete (see the mask in web/src/map/map.ts).
"""
import argparse
import json
import shutil
import time
from pathlib import Path

import duckdb
import numpy as np

import bake
from bake import ROOT, assign_levels, build_tiles, log

LENS_L, LENS_R = 0.02, 0.96      # the part of the unit width that papers occupy
LIFE_GUTTER = 0.035              # never-cited papers have no half-life: a lane of their own
LIFE_START = 0.06
LENSES = ["cites", "now", "life"]


def jitter(n):
    """Deterministic 0..1 per pid: spreads papers that share an integer value."""
    pid = np.arange(n, dtype=np.uint64)
    return (((pid * np.uint64(2654435761)) & np.uint64(0xFFFFFFFF)) >> np.uint64(8)).astype(np.float64) / 16777216.0


def lens_u(lens, cites, half, recent, life, j, mx):
    """`life` is the paper's age in years, counting its publication year (so at least 1)."""
    if lens == "cites":
        return np.log10(cites + 1.0 + j) / mx
    if lens == "now":
        return np.log10(cites * recent / 255.0 + 1.0 + j) / mx
    if lens == "life":
        u = LIFE_START + (1 - LIFE_START) * np.clip((half + j) / life, 0, 1)
        return np.where(half == 255, LIFE_GUTTER * j, u)
    raise ValueError(lens)


def lens_max(lens, cites, recent):
    if lens == "cites":
        return float(np.log10(cites.max() + 2.0))
    if lens == "now":
        return float(np.log10((cites * recent / 255.0).max() + 2.0))
    return 1.0


def home_window(xi, yi, level):
    """Where the opening view of a masked lens starts: about where the coarse
    tiles stop being complete, so the window opens full rather than half empty."""
    L = 3    # the app draws a masked lens one level deeper than the main map
    x = xi / 4294967296.0
    cuts = []
    for row in range(1 << L):
        cut = 0.0
        for col in range(1 << L):
            inside = ((xi >> np.uint32(32 - L)) == col) & ((yi >> np.uint32(32 - L)) == row)
            own = inside & (level == L)
            deeper = inside & (level > L)
            if own.any() and deeper.any():
                cut = max(cut, float(x[own].min()))
        if cut > 0:
            cuts.append(cut)
    return float(max(cuts)) if cuts else 0.0     # the busiest years set it: no row opens with a gap


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs")
    ap.add_argument("--lens", action="append", choices=LENSES, help="default: all of them")
    ap.add_argument("--meta-only", action="store_true", help="recompute the entries in meta.json from the tiles already baked")
    args = ap.parse_args()
    out = ROOT / "data" / "build" / args.name
    serve = out / "serve"
    meta = json.loads((serve / "meta.json").read_text())
    N = meta["papers"]

    cites = np.fromfile(serve / "cites.u32", dtype=np.uint32)
    half = np.fromfile(serve / "half.u8", dtype=np.uint8)
    recent = np.fromfile(serve / "recent.u8", dtype=np.uint8)
    area = np.fromfile(serve / "area.u8", dtype=np.uint8)
    year = np.fromfile(serve / "year.u16", dtype=np.uint16).astype(np.int64)
    yn = np.fromfile(serve / "y.f64", dtype=np.float64)
    refs_idx = np.fromfile(serve / "refs.idx", dtype=np.uint32)
    refs_dat = np.fromfile(serve / "refs.dat", dtype=np.uint32)
    assert len(cites) == len(yn) == N
    yi = np.minimum(yn * 4294967296.0, 4294967295.0).astype(np.uint32)
    yr8 = np.clip(year - 1900, 0, 255).astype(np.uint8)
    j = jitter(N)
    c64, h64, r64 = cites.astype(np.float64), half.astype(np.float64), recent.astype(np.float64)
    # the year as the tiles carry it (one byte from 1900), so the app computes the same positions
    life = np.maximum(meta["lastYear"] + 1 - (1900 + yr8.astype(np.float64)), 1.0)

    titles = bylines = None
    con = duckdb.connect()
    st = None if args.meta_only else con.execute(f"""
      select title,
             array_to_string(authors[1:3], ', ') ||
               case when n_authors > 3 then ' +' || (n_authors - 3) else '' end as byline
      from read_parquet('{out}/papers.parquet') order by pid""").fetch_arrow_table()
    if st is not None:
        titles = st["title"].combine_chunks()
        bylines = st["byline"].combine_chunks()
        del st
        log("strings loaded")

    lenses = meta.get("lenses", {})
    for lens in args.lens or LENSES:
        mx = lens_max(lens, c64, r64)
        u = lens_u(lens, c64, h64, r64, life, j, mx)
        x = np.clip(LENS_L + (LENS_R - LENS_L) * u, 0, 1 - 1e-12)
        xi = np.minimum(x * 4294967296.0, 4294967295.0).astype(np.uint32)
        masked = lens != "life"
        # masked lenses fill tiles from the right; ties cannot happen often enough to matter
        prio = np.argsort(np.argsort(-x, kind="stable"), kind="stable") if masked else None
        if args.meta_only:
            level = np.fromfile(serve / "lens" / lens / "lvl.u8", dtype=np.uint8)
            lenses[lens] = {**lenses[lens], "max": mx, "masked": masked,
                            "home": [round(max(0.0, home_window(xi, yi, level) - 0.012), 4) if masked else 0.0, 1.0]}
            log(f"lens {lens}: {lenses[lens]}")
            continue
        log(f"lens {lens}: assigning levels")
        level = assign_levels(xi, yi, prio)
        new = serve / "lens" / f"{lens}.new"
        if new.exists():
            shutil.rmtree(new)
        new.mkdir(parents=True)
        level.tofile(new / "lvl.u8")
        n_tiles, maxL = build_tiles(out, new, xi, yi, level, cites, area, half, recent, yr8,
                                    refs_idx, refs_dat, titles, bylines, prio)
        live = serve / "lens" / lens
        if live.exists():
            old = serve / "lens" / f"{lens}.old"
            if old.exists():
                shutil.rmtree(old)
            live.rename(old)
            new.rename(live)
            shutil.rmtree(old, ignore_errors=True)
        else:
            new.rename(live)
        lenses[lens] = {
            "max": mx, "maxLevel": int(level.max()), "tiles": n_tiles, "masked": masked,
            "home": [round(max(0.0, home_window(xi, yi, level) - 0.012), 4) if masked else 0.0, 1.0],
        }
        log(f"lens {lens}: done ({lenses[lens]})")

    # meta.json last: its change is what tells a running server to load the map afresh
    meta["lenses"] = lenses
    tmp = serve / "meta.json.tmp"
    tmp.write_text(json.dumps(meta, separators=(",", ":")))
    tmp.replace(serve / "meta.json")
    log("done")


if __name__ == "__main__":
    main()
