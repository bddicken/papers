"""
The most cited paper of each slice of the time axis, for sizing dots to the
years in view.

The map draws a paper's dot by its citations. Zoomed to a stretch of years
whose best paper is far below the map's best, every dot would be small; the
client scales them so the largest paper of the years in view is always about
the same size (web/src/map/map.ts, sizeGain). It needs to know that largest
paper without loading every tile: meta.json carries "timeTop", the highest
citation count among the papers in each of BINS equal slices of world y (the
time axis as drawn, so recent years, which get more room, get more slices).

bake.py writes it. Run this file to add it to a map baked before it existed:

  python pipeline/timetop.py --name cs
"""
import argparse
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BINS = 2048


def time_top(yw, cites):
    """cites of the most cited paper in each of BINS slices of world y (0..1)"""
    top = np.zeros(BINS, dtype=np.int64)
    idx = np.clip((np.asarray(yw, dtype=np.float64) * BINS).astype(np.int64), 0, BINS - 1)
    np.maximum.at(top, idx, np.asarray(cites, dtype=np.int64))
    return top.tolist()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs")
    args = ap.parse_args()
    serve = ROOT / "data" / "build" / args.name / "serve"
    meta = json.loads((serve / "meta.json").read_text())
    yw = np.fromfile(serve / "y.f64", dtype=np.float64)
    cites = np.fromfile(serve / "cites.u32", dtype=np.uint32)
    assert len(yw) == len(cites) == meta["papers"], (len(yw), len(cites), meta["papers"])
    meta.pop("yearTop", None)
    meta["timeTop"] = time_top(yw, cites)
    tmp = serve / "meta.json.tmp"
    tmp.write_text(json.dumps(meta, separators=(",", ":")))
    tmp.replace(serve / "meta.json")
    top = np.array(meta["timeTop"])
    print(f"{args.name}: top paper overall {top.max():,} cites; in the newest tenth of the axis: {top[-BINS // 10:].max():,}; empty slices: {(top == 0).sum()}")


if __name__ == "__main__":
    main()
