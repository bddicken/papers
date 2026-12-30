"""Stage 2: place every paper on the map.

  y  = publication date (fractional year; drawn on a log scale, see T0).
  x  = position in "idea space", in [0, 1].

x is built in three steps:

 1. Areas are ordered left to right so that areas citing each other sit side by
    side (a small minimum-linear-arrangement search over the area-to-area
    citation matrix). Topics are ordered inside their area the same way.
 2. Inside its topic each paper slides toward the mean position of the papers
    it cites and is cited by (the barycenter sweep used for layered graph
    drawing), so lineages line up vertically and work bridging two topics sits
    at the border between them.
 3. That raw coordinate is passed through a time-local CDF, so every era spans
    the full width and an area's width at a given year is its share of that
    year's research. The area boundaries this produces are saved as bands.json
    and drawn as the background streams of the map.

Writes layout.npz (x, y, u) and bands.json into data/build/<name>/.
"""
import argparse
import itertools
import json
import time
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from names import group_name


ROOT = Path(__file__).resolve().parent.parent
Y0, Y1 = 1900, 2028          # world extent of the time axis
# Research output roughly doubles every decade, so on a linear time axis the
# last fifteen years are a thin, crowded strip. The map's vertical axis is
# log(T0 - year) instead: recent decades get more room, old ones are compressed
# but never vanish. T0 sets how strong the effect is (2040: a year around 2026
# is drawn ~4.5x taller than a year around 1976).
T0 = 2040.0


def warp(t):
    """year -> world y in [0, 1]"""
    return (np.log(T0 - Y0) - np.log(T0 - np.asarray(t, dtype=np.float64))) / (np.log(T0 - Y0) - np.log(T0 - Y1))
UBINS = 4096
SWEEPS = 24


def log(msg, t0=[time.time()]):
    print(f"[{time.time() - t0[0]:7.1f}s] {msg}", flush=True)


def hash01(ids, salt):
    """Deterministic uniform [0,1) per id."""
    h = (ids.astype(np.uint64) + np.uint64(salt)) * np.uint64(0x9E3779B97F4A7C15)
    h ^= h >> np.uint64(29)
    h *= np.uint64(0xBF58476D1CE4E5B9)
    h ^= h >> np.uint64(32)
    return (h >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def fractional_year(date, year, ids):
    """Dates are often only known to the year or month (they arrive as Jan 1 or
    the 1st of a month). Spread those over the period they stand for instead of
    stacking them on one line."""
    d = date.astype("datetime64[D]")
    y = d.astype("datetime64[Y]")
    m = d.astype("datetime64[M]")
    yi = y.astype(np.int64) + 1970
    ylen = ((y + np.timedelta64(1, "Y")).astype("datetime64[D]") - y.astype("datetime64[D]")).astype(np.float64)
    doy = (d - y.astype("datetime64[D]")).astype(np.float64)
    mlen = ((m + np.timedelta64(1, "M")).astype("datetime64[D]") - m.astype("datetime64[D]")).astype(np.float64)
    dom = (d - m.astype("datetime64[D]")).astype(np.float64)
    r = hash01(ids, 1)
    jan1 = (doy == 0)
    first = (dom == 0) & ~jan1
    # A proceedings volume gives all its papers one date, which would string them
    # along a single horizontal line: spread exact dates over about three weeks.
    frac = np.clip((doy + 0.5 + (r - 0.5) * 22.0) / ylen, 0.0, 1.0 - 1e-9)
    frac = np.where(first, (doy + r * mlen) / ylen, frac)   # within the month
    frac = np.where(jan1, r, frac)               # within the year
    bad = np.isnat(d)
    yi = np.where(bad, year, yi)
    frac = np.where(bad, r, frac)
    # Recorded dates still pile up on a few days (a proceedings volume indexed
    # on one date, say), which would draw as hard horizontal stripes. So the
    # position inside a year is mostly the paper's *rank* within that year,
    # which keeps the order of publication but spreads the piles out.
    o = np.lexsort((frac, yi))
    ys = yi[o]
    starts = np.flatnonzero(np.r_[True, ys[1:] != ys[:-1]])
    counts = np.diff(np.r_[starts, len(o)])
    rank = np.arange(len(o)) - np.repeat(starts, counts)
    q = np.empty(len(o))
    q[o] = (rank + 0.5) / np.repeat(counts, counts)
    frac = 0.25 * frac + 0.75 * q
    return yi + np.clip(frac, 0.0, 1.0 - 1e-9)


def arrangement_cost(S, pos):
    return float((S * np.abs(pos[:, None] - pos[None, :])).sum())


def seriate(S, iters=4000, seed=0):
    """Order items on a line so strongly linked items are close (min linear
    arrangement). Spectral start, then insertion / swap local search."""
    n = len(S)
    S = (S + S.T) / 2.0
    np.fill_diagonal(S, 0)
    d = S.sum(1) + 1e-12
    L = np.eye(n) - S / np.sqrt(d[:, None] * d[None, :])
    w, v = np.linalg.eigh(L)
    order = list(np.argsort(v[:, 1] / np.sqrt(d)))
    rng = np.random.default_rng(seed)

    def cost(o):
        pos = np.empty(n)
        pos[o] = np.arange(n)
        return arrangement_cost(S, pos)

    best = cost(order)
    improved = True
    while improved:
        improved = False
        for i in range(n):
            for j in range(n):
                if i == j:
                    continue
                o = order.copy()
                item = o.pop(i)
                o.insert(j, item)
                c = cost(o)
                if c < best - 1e-12:
                    best, order, improved = c, o, True
    return order


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs")
    args = ap.parse_args()
    out = ROOT / "data" / "build" / args.name

    tb = pq.read_table(out / "papers.parquet", columns=["pid", "id", "date", "year", "topic", "area", "cites"])
    pid = tb["pid"].to_numpy()
    assert (pid == np.arange(len(pid))).all(), "papers.parquet must be ordered by pid"
    N = len(pid)
    ids = tb["id"].to_numpy()
    year = tb["year"].to_numpy().astype(np.int64)
    date = tb["date"].to_numpy(zero_copy_only=False)
    topic_id = tb["topic"].to_numpy()
    area = tb["area"].to_numpy().astype(np.int64)
    cites = tb["cites"].to_numpy().astype(np.float64)
    del tb
    t = np.clip(fractional_year(date, year, ids), Y0, Y1 - 1e-6)
    w = np.sqrt(cites + 1.0)          # "mass": how much room a paper asks for
    log(f"{N:,} papers")

    e = pq.read_table(out / "edges.parquet")
    src = e["src"].to_numpy().astype(np.int32)
    dst = e["dst"].to_numpy().astype(np.int32)
    del e
    log(f"{len(src):,} edges")

    # ---- order areas, then topics inside areas -----------------------------
    spec = json.loads((out / "areas.json").read_text())
    area_defs = spec["areas"]
    topics, tix = np.unique(topic_id, return_inverse=True)
    T, NA = len(topics), len(area_defs)
    t_area = np.zeros(T, dtype=np.int64)
    t_area[tix] = area
    M = np.bincount(tix[src].astype(np.int64) * T + tix[dst], minlength=T * T).reshape(T, T).astype(np.float64)
    M = M + M.T
    onehot = np.zeros((T, NA)); onehot[np.arange(T), t_area] = 1
    MA = onehot.T @ M @ onehot
    da = MA.sum(1) + 1e-9
    SA = MA / np.sqrt(da[:, None] * da[None, :])
    np.fill_diagonal(SA, 0)
    area_mass0 = np.bincount(area, weights=w, minlength=NA)

    def flat_cost(ms):
        pos = np.empty(NA)
        pos[[a for m in ms for a in m]] = np.arange(NA)
        return arrangement_cost(SA, pos)

    if spec.get("groups"):
        # hand-made colour groups: order the groups, then the areas inside each
        group_defs = spec["groups"]
        NG = len(group_defs)
        a_group = np.zeros(NA, dtype=np.int64)
        for gi, g in enumerate(group_defs):
            a_group[g["areas"]] = gi
        gh = np.zeros((NA, NG)); gh[np.arange(NA), a_group] = 1
        MG = gh.T @ MA @ gh
        dg = MG.sum(1) + 1e-9
        group_order = seriate(MG / np.sqrt(dg[:, None] * dg[None, :]))
        members = [[a for a in range(NA) if a_group[a] == g] for g in group_order]
        improved = True
        while improved:
            improved = False
            for gi in range(NG):
                best_c, best_p = flat_cost(members), members[gi]
                for perm in itertools.permutations(members[gi]):
                    trial = members[:gi] + [list(perm)] + members[gi + 1:]
                    c = flat_cost(trial)
                    if c < best_c - 1e-12:
                        best_c, best_p, improved = c, list(perm), True
                members[gi] = best_p
    else:
        # no hand-made groups: order all areas along the line, then cut the line
        # into at most eight runs of neighbours (eight is as many colours as stay
        # tellable apart), merging neighbouring runs until eight are left.
        order = seriate(SA)
        members = [[a] for a in order if area_mass0[a] > 0] or [[a] for a in order]
        empty = [a for a in order if area_mass0[a] <= 0 and [a] not in members]
        while len(members) > 8:
            # the smallest neighbouring pair goes first (so the eight end up
            # comparable in size); among near-equals, the pair that cites each
            # other most
            total = area_mass0.sum()
            def tie(i):
                link = sum(SA[x, y] for x in members[i] for y in members[i + 1]) / (len(members[i]) * len(members[i + 1]))
                size = sum(area_mass0[x] for x in members[i] + members[i + 1]) / total
                return link * 0.15 - size
            i = max(range(len(members) - 1), key=tie)
            members[i:i + 2] = [members[i] + members[i + 1]]
        members[-1] += empty
        NG = len(members)
        a_group = np.zeros(NA, dtype=np.int64)
        group_defs = []
        for gi, m in enumerate(members):
            a_group[m] = gi
            top = sorted(m, key=lambda x: -area_mass0[x])
            name = group_name(args.name, area_defs[top[0]]["short"])   # two or three words: see names.py
            group_defs.append({"key": f"g{gi}", "name": name, "areas": [int(x) for x in m]})
        group_order = list(range(NG))
    area_order = [a for m in members for a in m]
    group_rank = np.empty(NG, dtype=np.int64); group_rank[group_order] = np.arange(NG)
    area_rank = np.empty(NA, dtype=np.int64); area_rank[area_order] = np.arange(NA)
    log("group order: " + " | ".join(group_defs[g]["key"] for g in group_order))
    log("area order: " + " | ".join(area_defs[a]["key"] for a in area_order))

    # topics: barycenter of linked topics, ranked within their area
    dt = M.sum(1) + 1e-9
    Sn = M / dt[:, None]
    np.fill_diagonal(Sn, 0)
    tpos = area_rank[t_area] + 0.5
    for _ in range(60):
        bary = (Sn @ tpos) / (Sn.sum(1) + 1e-12)
        o = np.lexsort((bary, area_rank[t_area]))
        k = np.empty(T); k[o] = np.arange(T)
        first = np.zeros(NA); cnt = np.bincount(area_rank[t_area], minlength=NA)
        first[1:] = np.cumsum(cnt)[:-1]
        tpos = area_rank[t_area] + (k - first[area_rank[t_area]] + 0.5) / cnt[area_rank[t_area]]
    topic_order = np.argsort(tpos)            # topic index, left to right
    topic_rank = np.empty(T, dtype=np.int64); topic_rank[topic_order] = np.arange(T)

    # ---- raw coordinate u: topic slots sized by mass, papers ranked inside --
    tmass = np.bincount(tix, weights=w, minlength=T)
    slot_w = tmass[topic_order] / tmass.sum()
    slot_lo_sorted = np.concatenate([[0], np.cumsum(slot_w)[:-1]])
    slot_lo = np.empty(T); slot_lo[topic_order] = slot_lo_sorted
    slot_wd = np.empty(T); slot_wd[topic_order] = slot_w
    key = topic_rank[tix]

    def place(score):
        """Rank papers by `score` inside each topic; spread by cumulative mass."""
        o = np.lexsort((score, key))
        cw = np.cumsum(w[o])
        ko = key[o]
        starts = np.flatnonzero(np.r_[True, ko[1:] != ko[:-1]])
        base = np.repeat(np.r_[0.0, cw[starts[1:] - 1]], np.diff(np.r_[starts, len(o)]))
        v = (cw - base - w[o] * 0.5) / tmass[topic_order][ko]
        u = np.empty(N)
        u[o] = slot_lo_sorted[ko] + v * slot_w[ko]
        return u

    u = place(hash01(ids, 2))
    deg = (np.bincount(src, minlength=N) + np.bincount(dst, minlength=N)).astype(np.float64)
    has = deg > 0
    for it in range(SWEEPS):
        s = np.bincount(src, weights=u[dst], minlength=N) + np.bincount(dst, weights=u[src], minlength=N)
        bary = np.where(has, s / np.maximum(deg, 1), u)
        # uncited, citation-less papers have no pull; keep them spread out
        target = np.where(has, 0.85 * bary + 0.15 * u, u)
        u_new = place(target)
        shift = float(np.abs(u_new - u).mean())
        u = u_new
        if it % 4 == 0 or it == SWEEPS - 1:
            log(f"sweep {it + 1}/{SWEEPS}: mean shift {shift:.5f}")
        if shift < 2e-6:
            log(f"settled after {it + 1} sweeps")
            break

    # ---- time-local CDF: every era fills the width --------------------------
    NY = Y1 - Y0
    yb = np.clip(np.floor(t).astype(np.int64) - Y0, 0, NY - 1)
    ub = np.clip((u * UBINS).astype(np.int64), 0, UBINS - 1)
    H = np.bincount(yb * UBINS + ub, weights=w, minlength=NY * UBINS).reshape(NY, UBINS)
    # Each year's distribution along u. A year with plenty of papers speaks for
    # itself (only a light blend with its neighbours, so stream edges do not
    # jitter); a sparse early year borrows widely from the years around it.
    def smooth_years(sigma, reach):
        out = np.zeros_like(H)
        for k in range(-reach, reach + 1):
            kv = np.exp(-0.5 * (k / sigma) ** 2)
            lo, hi = max(0, k), min(NY, NY + k)
            out[lo - k:hi - k] += kv * H[lo:hi]
        return out
    def as_dist(a):
        return a / np.maximum(a.sum(1, keepdims=True), 1e-12)
    n_row = np.bincount(yb, minlength=NY).astype(np.float64)
    own = (n_row / (n_row + 4000.0))[:, None]          # how far a year can be trusted on its own
    Hs = own * as_dist(smooth_years(0.8, 3)) + (1 - own) * as_dist(smooth_years(2.5, 9))
    # light smoothing along u as well so boundaries do not stair-step
    ku = np.exp(-0.5 * (np.arange(-6, 7) / 2.0) ** 2); ku /= ku.sum()
    Hs = np.apply_along_axis(lambda r: np.convolve(r, ku, mode="same"), 1, Hs)
    glob = H.sum(0) / H.sum()
    # a little of the all-time distribution everywhere, so a year with almost
    # nothing still has every stream (worth ~60 papers against the year's own)
    Hs = as_dist(Hs) * n_row[:, None] + 60.0 * glob[None, :]
    C = np.cumsum(Hs, axis=1)
    C = np.concatenate([np.zeros((NY, 1)), C], axis=1) / C[:, -1:]   # (NY, UBINS+1)

    def remap(tq, uq):
        """x = CDF_t(u), bilinear in (year, u)."""
        fy = np.clip(tq - Y0 - 0.5, 0, NY - 1 - 1e-9)
        y0 = np.floor(fy).astype(np.int64); y1 = np.minimum(y0 + 1, NY - 1); wy = fy - y0
        fu = np.clip(uq * UBINS, 0, UBINS - 1e-9)
        u0 = np.floor(fu).astype(np.int64); wu = fu - u0
        a = C[y0, u0] * (1 - wu) + C[y0, u0 + 1] * wu
        b = C[y1, u0] * (1 - wu) + C[y1, u0 + 1] * wu
        return a * (1 - wy) + b * wy

    x = np.clip(remap(t, u), 0.0, 1.0 - 1e-9)
    log("remapped")

    np.savez(out / "layout.npz", x=x, y=t, yw=warp(t), u=u)

    # ---- bands: where each area / topic sits, year by year ------------------
    years = np.arange(Y0, Y1 + 1, dtype=np.float64)       # band edges sampled on Jan 1
    def edge_curve(uval):
        return np.round(remap(years, np.full(len(years), uval)), 5).tolist()

    area_mass = np.bincount(area, weights=w, minlength=NA)
    area_n = np.bincount(area, minlength=NA)
    a_lo = np.full(NA, 1.0); a_hi = np.zeros(NA)
    for k in range(T):
        a = t_area[k]
        a_lo[a] = min(a_lo[a], slot_lo[k]); a_hi[a] = max(a_hi[a], slot_lo[k] + slot_wd[k])
    tn = np.bincount(tix, minlength=T)
    names = {}
    try:
        import duckdb
        con = duckdb.connect(str(out / "work.duckdb"), read_only=True)
        names = dict(con.execute("select topic, name from topics").fetchall())
        con.close()
    except Exception as ex:  # names are cosmetic
        log(f"(topic names unavailable: {ex})")
    bands = {
        "y0": Y0, "y1": Y1, "t0": T0, "years": years.tolist(),
        "label": spec["label"],
        "groups": [{"id": int(g), "key": group_defs[g]["key"], "name": group_defs[g]["name"],
                    "slot": int(group_rank[g])} for g in group_order],
        "areas": [{"id": int(a), "key": area_defs[a]["key"], "name": area_defs[a]["name"],
                   "short": area_defs[a]["short"], "group": int(a_group[a]), "slot": int(group_rank[a_group[a]]),
                   "rank": int(area_rank[a]), "papers": int(area_n[a]),
                   "lo": edge_curve(a_lo[a]), "hi": edge_curve(a_hi[a])}
                  for a in area_order if area_n[a] > 0],
        "topics": [{"id": int(topics[k]), "name": names.get(int(topics[k]), str(topics[k])),
                    "area": int(t_area[k]), "papers": int(tn[k]),
                    "lo": edge_curve(slot_lo[k]), "hi": edge_curve(slot_lo[k] + slot_wd[k])}
                   for k in topic_order if tn[k] > 0],
    }
    (out / "bands.json").write_text(json.dumps(bands, separators=(",", ":")))
    log(f"layout.npz + bands.json written ({T} topics, {NA} areas)")


if __name__ == "__main__":
    main()
