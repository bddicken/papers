"""Re-verify the most cited papers against the live OpenAlex API.

The bulk snapshot has a known failure mode: a famous paper's record can be
carrying another work's title, DOI and date (the 2026-10 snapshot has "Attention
Is All You Need" filed under the title of an unrelated 2023 paper), and its
citations can be split across duplicate records. The live API has since been
corrected, and also reports which ids were merged into which.

This fetches current metadata for the top papers of a build (most cited first,
suspicious ones before that) and appends it to data/raw/repair/api.jsonl.
corpus.py applies whatever is in that file the next time it runs.

Without an API key OpenAlex allows about 1,000 requests (100 papers each) per
day per IP address, so this is budget-aware and resumable: run it again
tomorrow and it carries on down the list. With OPENALEX_API_KEY set the budget
is ten times larger.

    .venv/bin/python pipeline/repair.py [--name cs] [--max-requests 950]
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "raw" / "repair"
SELECT = "id,doi,title,publication_year,publication_date,type,cited_by_count,primary_location,authorships"
MAX_AUTHORS = 12


def wid(url):
    return int(url.rsplit("/W", 1)[1])


def fetch(ids, key, select=SELECT):
    q = {"filter": "openalex:" + "|".join(f"W{i}" for i in ids), "per-page": "100", "select": select}
    if key:
        q["api_key"] = key
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(q, safe=":|,")
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "papers-map/0.1"}), timeout=60) as r:
                remaining = r.headers.get("x-ratelimit-remaining")
                return json.load(r), int(remaining) if remaining and remaining.isdigit() else None
        except urllib.error.HTTPError as e:
            if e.code == 429:
                return None, 0
            time.sleep(2 * (attempt + 1))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return None, None


def records(ids, data):
    merged = {wid(m["id"]): wid(m["merge_into_id"]) for m in (data.get("meta") or {}).get("merged_ids") or []}
    by = {}
    for w in data["results"]:
        src = ((w.get("primary_location") or {}).get("source") or {})
        au = [a.get("author", {}).get("display_name") for a in (w.get("authorships") or [])]
        au = [a for a in au if a]
        by[wid(w["id"])] = {
            "title": w.get("title"), "year": w.get("publication_year"), "date": w.get("publication_date"),
            "doi": (w.get("doi") or "").replace("https://doi.org/", "") or None, "type": w.get("type"),
            "cites": w.get("cited_by_count"), "venue": src.get("display_name"),
            "authors": au[:MAX_AUTHORS], "n_authors": len(au),
        }
    for i in ids:
        canon = merged.get(i, i)
        rec = by.get(canon)
        yield {"id": i, "canon": canon, **rec} if rec else {"id": i, "canon": canon, "gone": True}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="cs")
    ap.add_argument("--max-requests", type=int, default=950)
    ap.add_argument("--reserve", type=int, default=25, help="stop when this few API requests remain today")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    cache = OUT / "api.jsonl"
    done = set()
    if cache.exists():
        with cache.open() as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                # "gone" answers are retried: an earlier version of this script
                # recorded merged ids that way, and a later line always wins
                if rec.get("gone"):
                    done.discard(rec["id"])
                else:
                    done.add(rec["id"])
    papers = ROOT / "data" / "build" / args.name / "papers.parquet"
    con = duckdb.connect()
    # suspicious records (citations that predate the paper) first, then by citations
    ids = [r[0] for r in con.execute(f"""
        select id from '{papers}'
        order by (year_listed is not null and cites >= 100) desc, cites desc
        limit {args.max_requests * 100 + len(done)}""").fetchall()]
    todo = [i for i in ids if i not in done][: args.max_requests * 100]
    batches = [todo[i:i + 100] for i in range(0, len(todo), 100)]
    print(f"{len(done):,} already verified; {len(todo):,} to check in {len(batches)} requests", flush=True)
    key = os.environ.get("OPENALEX_API_KEY")
    n = changed = 0
    stop = False
    with cache.open("a") as f, ThreadPoolExecutor(4) as pool:
        for k in range(0, len(batches), 4):
            if stop:
                break
            for batch, (data, remaining) in zip(batches[k:k + 4], pool.map(lambda b: fetch(b, key), batches[k:k + 4])):
                if data is None:
                    stop = stop or remaining == 0
                    continue
                for rec in records(batch, data):
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    n += 1
                    changed += rec["canon"] != rec["id"]
                if remaining is not None and remaining <= args.reserve:
                    stop = True
            f.flush()
            if (k // 4) % 25 == 0:
                print(f"  {n:,} verified, {changed:,} merged ids so far", flush=True)
    print(f"done: {n:,} verified this run ({changed:,} were merged into another record)"
          + ("; stopped at today's API budget" if stop else ""), flush=True)


if __name__ == "__main__":
    main()
