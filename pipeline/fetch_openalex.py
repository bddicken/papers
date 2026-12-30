"""Column-projected mirror of the OpenAlex `works` Parquet snapshot.

The public snapshot is ~744 GB, most of which is abstracts, affiliations and
URLs. We only need titles, dates, topics, authors, venues and the reference
lists, so each remote file is opened over S3 and only the needed leaf columns
are range-read (~70 GB of transfer). Each input file becomes two local files:

  data/raw/works/NNNN.parquet  one row per (non-xpac, non-paratext) work
  data/raw/refs/NNNN.parquet   (id, year, refs[]) for every work with references

Resumable: finished files are skipped, partial files are never left behind.

    .venv/bin/python pipeline/fetch_openalex.py [--workers 12] [--limit N]
"""
import argparse
import json
import multiprocessing as mp
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
MANIFEST_URL = "https://openalex.s3.amazonaws.com/data/parquet/works/manifest"

COLUMNS = [
    "id", "doi", "title", "publication_date", "publication_year", "language", "type",
    "authorships.list.element.author.display_name", "authors_count",
    "primary_topic.id", "primary_topic.score", "topics.list.element.id",
    "primary_location.source.display_name", "primary_location.source.id",
    "is_paratext", "is_retracted", "is_xpac",
    "referenced_works.list.element", "cited_by_count", "fwci",
]
MAX_AUTHORS = 12


def load_manifest():
    path = RAW / "manifest.json"
    if not path.exists():
        RAW.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(MANIFEST_URL, timeout=60) as r:
            path.write_bytes(r.read())
    m = json.loads(path.read_text())
    files = m.get("files") or m.get("entries")
    return [(i, f["url"].replace("s3://", ""), f["meta"]["content_length"], f["meta"]["record_count"])
            for i, f in enumerate(files)]


def _tail_int(arr, prefix_len, typ):
    """'https://openalex.org/W123' -> 123 (null stays null, junk -> null)."""
    import pyarrow as pa, pyarrow.compute as pc
    s = pc.utf8_slice_codeunits(arr, prefix_len)
    try:
        return pc.cast(s, typ)
    except pa.ArrowInvalid:
        ok = pc.match_substring_regex(s, r"^[0-9]{1,18}$")
        return pc.cast(pc.if_else(ok, s, None), typ)


def _relist(arr, values):
    """Rebuild a list array (nulls -> empty lists) around transformed child values."""
    import numpy as np, pyarrow as pa, pyarrow.compute as pc
    lens = pc.list_value_length(arr).fill_null(0).to_numpy(zero_copy_only=False).astype(np.int64)
    offsets = np.zeros(len(lens) + 1, dtype=np.int32)
    np.cumsum(lens, out=offsets[1:])
    return pa.ListArray.from_arrays(pa.array(offsets, pa.int32()), values)


def transform(tb):
    import pyarrow as pa, pyarrow.compute as pc
    tb = tb.combine_chunks()
    col = lambda n: tb[n].chunk(0) if tb[n].num_chunks else pa.array([], tb[n].type)
    wid = _tail_int(col("id"), 22, pa.int64())
    year = pc.cast(col("publication_year"), pa.int16(), safe=False)

    refs_l = col("referenced_works")
    ref_vals = _tail_int(pc.list_flatten(refs_l), 22, pa.int64())
    refs = _relist(refs_l, ref_vals)
    n_refs = pc.list_value_length(refs)

    refs_tb = pa.table({"id": wid, "year": year, "refs": refs}).filter(
        pc.and_(pc.greater(n_refs, 0), pc.is_valid(wid)))

    au_l = col("authorships")
    au_vals = pc.list_flatten(au_l).field("author").field("display_name")
    authors = pc.list_slice(_relist(au_l, au_vals), 0, MAX_AUTHORS)

    pt = col("primary_topic")
    tp_l = col("topics")
    topics = _relist(tp_l, _tail_int(pc.list_flatten(tp_l).field("id"), 22, pa.int32()))
    src = col("primary_location").field("source")

    works_tb = pa.table({
        "id": wid,
        "doi": pc.replace_substring(col("doi"), "https://doi.org/", "", max_replacements=1),
        "title": col("title"),
        "date": col("publication_date"),
        "year": year,
        "lang": pc.dictionary_encode(col("language")),
        "type": pc.dictionary_encode(col("type")),
        "authors": authors,
        "n_authors": col("authors_count"),
        "topic": _tail_int(pt.field("id"), 22, pa.int32()),
        "topic_score": pt.field("score"),
        "topics": topics,
        "venue": src.field("display_name"),
        "venue_id": _tail_int(src.field("id"), 22, pa.int64()),
        "retracted": col("is_retracted"),
        "n_refs": pc.cast(n_refs, pa.int32()),
        "cites": col("cited_by_count"),
        "fwci": pc.cast(col("fwci"), pa.float32()),
    })
    keep = pc.and_(pc.is_valid(wid), pc.and_(
        pc.invert(pc.fill_null(col("is_xpac"), False)),
        pc.invert(pc.fill_null(col("is_paratext"), False))))
    return works_tb.filter(keep), refs_tb


def fetch_one(job):
    idx, s3path, size, nrec = job
    import pyarrow as pa, pyarrow.parquet as pq
    from pyarrow import fs
    out_w = RAW / "works" / f"{idx:04d}.parquet"
    out_r = RAW / "refs" / f"{idx:04d}.parquet"
    if out_w.exists() and out_r.exists():
        return idx, 0, 0, 0, "skip"
    t0 = time.time()
    last = None
    for attempt in range(6):
        tmp_w = out_w.with_suffix(f".tmp{os.getpid()}")
        tmp_r = out_r.with_suffix(f".tmp{os.getpid()}")
        try:
            s3 = fs.S3FileSystem(anonymous=True, region="us-east-1",
                                 request_timeout=120, connect_timeout=20)
            pf = pq.ParquetFile(s3.open_input_file(s3path), pre_buffer=True)
            ww = rw = None
            rows = 0
            for rg in range(pf.metadata.num_row_groups):
                w, r = transform(pf.read_row_group(rg, columns=COLUMNS))
                rows += w.num_rows
                if ww is None:
                    ww = pq.ParquetWriter(tmp_w, w.schema, compression="zstd", compression_level=3)
                    rw = pq.ParquetWriter(tmp_r, r.schema, compression="zstd", compression_level=3)
                ww.write_table(w)
                rw.write_table(r)
            if ww is None:  # empty file
                w, r = transform(pf.schema_arrow.empty_table().select([]))
            ww.close(); rw.close()
            os.replace(tmp_r, out_r)
            os.replace(tmp_w, out_w)
            return idx, rows, out_w.stat().st_size + out_r.stat().st_size, time.time() - t0, "ok"
        except Exception as e:  # network hiccups: back off and retry the whole file
            last = repr(e)[:300]
            for p in (tmp_w, tmp_r):
                try: p.unlink()
                except FileNotFoundError: pass
            time.sleep(3 * (attempt + 1))
    return idx, 0, 0, time.time() - t0, "FAIL " + str(last)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    (RAW / "works").mkdir(parents=True, exist_ok=True)
    (RAW / "refs").mkdir(parents=True, exist_ok=True)
    jobs = load_manifest()
    todo = [j for j in jobs if not ((RAW / "works" / f"{j[0]:04d}.parquet").exists()
                                    and (RAW / "refs" / f"{j[0]:04d}.parquet").exists())]
    todo.sort(key=lambda j: -j[2])  # big files first so the tail is quick
    if args.limit:
        todo = todo[-args.limit:]
    total_src = sum(j[2] for j in todo)
    print(f"{len(jobs)} files in manifest, {len(todo)} to fetch ({total_src/1e9:.1f} GB at source)", flush=True)
    done_src = done_out = done_rows = fails = 0
    t0 = time.time()
    with mp.get_context("spawn").Pool(args.workers, maxtasksperchild=40) as pool:
        for n, (idx, rows, out_bytes, secs, status) in enumerate(pool.imap_unordered(fetch_one, todo), 1):
            done_src += jobs[idx][2]; done_out += out_bytes; done_rows += rows
            if status.startswith("FAIL"):
                fails += 1
                print(f"!! {idx:04d} {status}", flush=True)
            if n % 10 == 0 or n == len(todo):
                el = time.time() - t0
                eta = el / max(done_src, 1) * (total_src - done_src)
                print(f"[{n}/{len(todo)}] src {done_src/1e9:.1f}/{total_src/1e9:.1f} GB  "
                      f"local {done_out/1e9:.2f} GB  rows {done_rows/1e6:.1f}M  "
                      f"elapsed {el/60:.1f}m  eta {eta/60:.1f}m  fails {fails}", flush=True)
    print("DONE" if not fails else f"DONE with {fails} failures (re-run to retry)", flush=True)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
