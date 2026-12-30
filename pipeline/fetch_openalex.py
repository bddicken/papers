"""Column-projected mirror of the OpenAlex `works` Parquet snapshot.

The public snapshot is ~744 GB, most of which is abstracts and affiliations.
Each remote file is opened over S3 and only the needed leaf columns are
range-read. Each input file becomes three local files:

  data/raw/works/NNNN.parquet  one row per (non-xpac, non-paratext) work
  data/raw/refs/NNNN.parquet   (id, year, refs[]) for every work with references
  data/raw/links/NNNN.parquet  open copies and original publication pages

Also save the topic taxonomy needed by corpus.py. A links-only update
doesn't need it. Finished files are skipped on subsequent runs.

    .venv/bin/python pipeline/fetch_openalex.py [--workers 12] [--limit N]
    .venv/bin/python pipeline/fetch_openalex.py --links-only
"""
import argparse
import errno
import json
import multiprocessing as mp
import os
import re
import sys
import time
import urllib.request
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
BASE_URL = "https://openalex.s3.amazonaws.com/data/parquet/"

COLUMNS = [
    "id", "doi", "title", "publication_date", "publication_year", "language", "type",
    "authorships.list.element.author.display_name", "authors_count",
    "primary_topic.id", "primary_topic.score", "topics.list.element.id",
    "primary_location.source.display_name", "primary_location.source.id",
    "is_paratext", "is_retracted", "is_xpac",
    "referenced_works.list.element", "cited_by_count", "fwci",
]
LINK_COLUMNS = [
    "id", "doi", "is_paratext", "is_xpac",
    "best_oa_location.pdf_url", "best_oa_location.landing_page_url",
    "primary_location.pdf_url", "primary_location.landing_page_url",
    "locations.list.element.is_oa", "locations.list.element.pdf_url", "locations.list.element.landing_page_url",
]
MAX_AUTHORS = 12


def save(path, data):
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def manifest(entity, path, date=None):
    """Freeze remote file order. The numbers on disk are indices into this list."""
    cached = path.exists()
    if cached:
        data = path.read_bytes()
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(BASE_URL + entity + "/manifest.json", timeout=60) as r:
            data = r.read()
    m = json.loads(data)
    files = m.get("files") or m.get("entries")
    if (not files or m.get("entity", entity) != entity or
            any(not f.get("url", "").startswith(f"s3://openalex/data/parquet/{entity}/")
                or not {"content_length", "record_count"} <= f.get("meta", {}).keys() for f in files)):
        raise ValueError(f"Invalid OpenAlex {entity} manifest: {path}")
    if date and m.get("date") and m["date"] != date:
        raise ValueError(f"OpenAlex topics ({m['date']}) and works ({date}) differ. "
                         "Use the matching taxonomy or start a fresh mirror in an empty data/raw directory.")
    if not cached:
        save(path, data)
    return m.get("date"), files


def fetch_topics(date):
    """Install the small topic files under the names used by the original mirror."""
    folder = RAW / "taxonomy" / "topics"
    folder.mkdir(parents=True, exist_ok=True)
    _, files = manifest("topics", folder.parent / "topics.json", date)
    for entry in files:
        match = re.fullmatch(r"s3://openalex/data/parquet/topics/updated_date=([\d-]+)/(part_\d+\.parquet)",
                             entry["url"])
        if not match:
            raise ValueError(f"Unexpected topic file: {entry['url']}")
        path = folder / f"{match[1]}_{match[2]}"
        size = entry["meta"]["content_length"]
        if path.exists() and path.stat().st_size == size:
            continue
        url = BASE_URL + f"topics/updated_date={match[1]}/{match[2]}"
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
        if len(data) != size or not (data.startswith(b"PAR1") and data.endswith(b"PAR1")):
            raise ValueError(f"Incomplete topic download: {url}. Re-run to retry.")
        save(path, data)
    print(f"Topic taxonomy ready ({len(files)} files)", flush=True)


def load_manifest():
    path = RAW / "manifest.json"
    if not path.exists() and any(any((RAW / k).glob("*.parquet")) for k in ("works", "refs", "links")):
        raise ValueError(f"Numbered files already exist without {path}. Restore their original manifest "
                         "or start with an empty data/raw directory.")
    date, files = manifest("works", path)
    jobs = [(i, f["url"].removeprefix("s3://"), f["meta"]["content_length"], f["meta"]["record_count"])
            for i, f in enumerate(files)]
    return date, jobs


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


def keep_work(tb, wid):
    import pyarrow.compute as pc
    return pc.and_(pc.is_valid(wid), pc.and_(
        pc.invert(pc.fill_null(tb["is_xpac"], False)),
        pc.invert(pc.fill_null(tb["is_paratext"], False))))


def open_pdf(locations):
    """First open PDF per work. The preferred location can be a landing page."""
    import numpy as np, pyarrow as pa, pyarrow.compute as pc
    locations = locations.combine_chunks()
    flat = pc.list_flatten(locations)
    urls = pc.struct_field(flat, "pdf_url")
    keep = pc.and_(pc.struct_field(flat, "is_oa"), pc.is_valid(urls))
    parents = pc.filter(pc.list_parent_indices(locations), keep)
    # index_in maps each work to its first matching location, or null.
    first = pc.index_in(pa.array(np.arange(len(locations))), value_set=parents)
    return pc.take(pc.filter(urls, keep), first)


# Some primary locations lead to a legacy index, metadata feed, or storefront.
# Prefer a repository or publisher for the same work when OpenAlex lists one.
INDIRECT = r"(?i)^https?://(?:citeseerx\.ist\.psu\.edu|oai\.dtic\.mil|pqdtopen\.proquest\.com|www\.amazon\.com)/"


def source_pages(primary, locations):
    import pyarrow as pa, pyarrow.compute as pc
    mask = pc.fill_null(pc.match_substring_regex(primary, INDIRECT), False)
    if not pc.any(mask).as_py():
        return primary
    # Only this small subset needs a scan of all the work's locations.
    def choose(original, copies):
        pages = [loc.get("landing_page_url") for loc in (copies or []) if loc]
        pages = [url for url in pages if url and re.match(r"https?://[^/]+/.+", url) and not re.match(INDIRECT, url)]
        return next((url for url in pages if ".pdf" in url.lower()), pages[0] if pages else original)
    originals = pc.filter(primary, mask).to_pylist()
    others = pc.filter(locations, mask).to_pylist()
    urls = pa.array([choose(url, copies) for url, copies in zip(originals, others)], type=pa.string())
    return pc.replace_with_mask(primary.combine_chunks(), mask.combine_chunks(), urls)


def transform_links(tb):
    """Keep locations separate so an existing mirror only needs the new columns."""
    import pyarrow as pa, pyarrow.compute as pc
    wid = _tail_int(tb["id"], 22, pa.int64())
    best, primary = tb["best_oa_location"], tb["primary_location"]
    return pa.table({
        "id": wid,
        "doi": pc.replace_substring(tb["doi"], "https://doi.org/", "", max_replacements=1),
        "pdf_url": pc.coalesce(pc.struct_field(best, "pdf_url"), open_pdf(tb["locations"])),
        "oa_url": pc.struct_field(best, "landing_page_url"),
        "primary_pdf": pc.struct_field(primary, "pdf_url"),
        "landing_url": source_pages(pc.struct_field(primary, "landing_page_url"), tb["locations"]),
    }).filter(keep_work(tb, wid))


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
    return works_tb.filter(keep_work(tb, wid)), refs_tb


def missing(idx, links_only):
    paths = {name: RAW / name / f"{idx:04d}.parquet" for name in ("works", "refs", "links")}
    return {name: p for name, p in paths.items()
            if (name == "links" or not links_only) and not p.exists()}


def fetch_one(job):
    idx, s3path, size, nrec, links_only, staging = job
    import pyarrow.parquet as pq
    from pyarrow import fs
    out = missing(idx, links_only)
    if not out:
        return idx, 0, 0, 0, "skip"
    core = "works" in out or "refs" in out
    columns = list(dict.fromkeys((COLUMNS if core else []) + (LINK_COLUMNS if "links" in out else [])))
    tmp = {name: staging / f"{idx:04d}.{name}" for name in out}
    t0 = time.time()
    last = None
    for attempt in range(6):
        try:
            s3 = fs.S3FileSystem(anonymous=True, region="us-east-1",
                                 request_timeout=120, connect_timeout=20)
            source = s3.open_input_file(s3path)
            pf = pq.ParquetFile(source, pre_buffer=True)
            if source.size() != size or pf.metadata.num_rows != nrec:
                raise ValueError(f"{s3path} no longer matches the saved manifest")
            rows = 0
            with ExitStack() as stack:
                writers = {}
                for rg in range(max(1, pf.metadata.num_row_groups)):
                    tb = (pf.read_row_group(rg, columns=columns) if pf.metadata.num_row_groups
                          else pf.schema_arrow.empty_table())
                    tables = {}
                    if core:
                        tables["works"], tables["refs"] = transform(tb)
                    if "links" in out:
                        tables["links"] = transform_links(tb)
                    rows += tables["works" if core else "links"].num_rows
                    for name in out:
                        table = tables[name]
                        if name not in writers:
                            writers[name] = stack.enter_context(pq.ParquetWriter(
                                tmp[name], table.schema, compression="zstd", compression_level=3))
                        writers[name].write_table(table)
            for name, path in out.items():
                os.replace(tmp[name], path)
            return idx, rows, sum(p.stat().st_size for p in out.values()), time.time() - t0, "ok"
        except Exception as e:  # network hiccups: back off and retry the whole file
            if isinstance(e, (ValueError, PermissionError)) or getattr(e, "errno", None) == errno.ENOSPC:
                raise
            last = repr(e)[:300]
            for p in tmp.values():
                p.unlink(missing_ok=True)
            if attempt < 5:
                time.sleep(3 * (attempt + 1))
    return idx, 0, 0, time.time() - t0, "FAIL " + str(last)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--links-only", action="store_true", help="fetch reading links without the works or references")
    args = ap.parse_args()
    for name in (("links",) if args.links_only else ("works", "refs", "links")):
        (RAW / name).mkdir(parents=True, exist_ok=True)
    if args.workers < 1 or args.limit < 0:
        ap.error("--workers must be positive and --limit cannot be negative")
    date, jobs = load_manifest()
    print(f"OpenAlex snapshot {date or '(undated)'}", flush=True)
    if not args.links_only:
        fetch_topics(date)
    todo = [(*j, args.links_only) for j in jobs if missing(j[0], args.links_only)]
    todo.sort(key=lambda j: -j[2])  # big files first so the tail is quick
    if args.limit:
        todo = todo[-args.limit:]
    total_src = sum(j[2] for j in todo)
    print(f"{len(jobs)} files in manifest, {len(todo)} to fetch "
          f"({total_src/1e9:.1f} GB at source, reading selected columns only)", flush=True)
    if not todo:
        return
    done_src = done_out = done_rows = fails = 0
    t0 = time.time()
    # The parent cleans up unfinished writes even when Ctrl-C stops the workers.
    with TemporaryDirectory(dir=RAW, prefix=".download-") as tmp, \
            mp.get_context("spawn").Pool(min(args.workers, len(todo)), maxtasksperchild=40) as pool:
        tasks = ((*job, Path(tmp)) for job in todo)
        for n, (idx, rows, out_bytes, secs, status) in enumerate(pool.imap_unordered(fetch_one, tasks), 1):
            done_src += jobs[idx][2]; done_out += out_bytes; done_rows += rows
            if status.startswith("FAIL"):
                fails += 1
                print(f"!! {idx:04d} {status}", flush=True)
            if n == 1 or n % 10 == 0 or n == len(todo):
                el = time.time() - t0
                eta = el / max(done_src, 1) * (total_src - done_src)
                print(f"[{n}/{len(todo)}] src {done_src/1e9:.1f}/{total_src/1e9:.1f} GB  "
                      f"local {done_out/1e9:.2f} GB  rows {done_rows/1e6:.1f}M  "
                      f"elapsed {el/60:.1f}m  eta {eta/60:.1f}m  fails {fails}", flush=True)
    print("DONE" if not fails else f"DONE with {fails} failures (re-run to retry)", flush=True)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted. Rerun the same command to resume the download.", file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError) as e:
        sys.exit(f"OpenAlex download failed: {e}")
