"""Add reading links to a baked map without changing paper ids or rebuilding tiles.

    .venv/bin/python pipeline/fetch_openalex.py --links-only
    .venv/bin/python pipeline/links.py --all

The optional serve/links.sqlite is keyed by OpenAlex work id, not citation
rank. Only store open copies and source pages that add to the existing DOI.
"""
import argparse
import ipaddress
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import pyarrow as pa

import overrides
import repair

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
# Checked replacements for retired records, in the same [work id, URL, is_open]
# format as the optional live cache. Only consulted for works with no link or DOI.
ARCHIVED = Path(__file__).with_name("archived_links.jsonl")

ARXIV = re.compile(r"10\.48550/arxiv\.(\d{4}\.\d{4,5}|[a-z-]+/\d{7})", re.I)
ACM = re.compile(r"10\.1145/[1-9]\d{2,7}\.[1-9]\d{2,7}")
ACL = re.compile(r"10\.18653/v1/([a-z]\d\d-\d{4})", re.I)
ANTHOLOGY = re.compile(
    r"https?://(?:aclanthology\.org/|(?:www\.)?aclweb\.org/anthology/(?:[a-z]/[a-z]\d\d/)?)"
    r"([a-z]\d\d-\d{4}|\d{4}\.[a-z0-9.-]+\.\d+)(?:\.pdf|/)?", re.I)
OPEN_PDF = re.compile(
    r"https?://(?:ceur-ws\.org/Vol-\d+|papers\.nips\.cc/paper|proceedings\.neurips\.cc/paper_files/paper"
    r"|(?:www\.)?ijcai\.org/(?:proceedings\d*|papers\d*))/[^?#]+\.pdf", re.I)
RFC = re.compile(r"10\.17487/rfc0*([1-9]\d{0,4})", re.I)
CNKI = re.compile(r"https?://en\.cnki\.com\.cn/article(?:_|%5f)en/cjfdtotal-([a-z0-9]+)\.htm", re.I)
CQVIP = re.compile(r"https?://(?:www\.)?cqvip\.com/qk/[a-z0-9]+/[a-z0-9]+/([1-9]\d*)\.html", re.I)
NTRS = re.compile(r"https?://ntrs\.nasa\.gov/search\.jsp\?R=(\d{11})", re.I)
# A work-specific HTTP(S) URL. Discard home pages, credentials and non-web schemes.
WEB = re.compile(r"https?://((?:[\w-]+\.)+[\w-]+)(?::(\d{0,5}))?[/?][^\x00-\x1f\\]+", re.I)


def web_url(value):
    if not value:
        return None
    value = value.strip().replace("&amp;", "&")
    # Some repositories exported bare host/path pairs, including DSpace
    # handles served over HTTP on port 8080. Validate the complete URL below.
    if "://" not in value and "/" in value:
        value = ("http://" if value.partition("/")[0].endswith(":8080") else "https://") + value
    if "\\" in value:  # escaped punctuation in repository query strings
        path, sep, query = value.partition("?")
        value = path + sep + query.replace("\\", "%5C")
    m = WEB.fullmatch(value)
    if not m or (m[2] and not 0 < int(m[2]) <= 65535) or value.endswith(("/.", "/..")):
        return None
    # The old dissertation viewer redirects to a generic search. IAEE has
    # removed the individual pages under its old conference proceedings path.
    host = m[1].lower()
    if host == "pqdtopen.proquest.com" or (
            host in ("www.iaee.org", "iaee.org") and "/proceedings/article/" in value):
        return None
    # OpenAlex now uses the overseas CNKI site with the same article id.
    if host == "en.cnki.com.cn" and (article := CNKI.fullmatch(value)):
        return "https://oversea.cnki.net/kcms/detail/detail.aspx?dbcode=CJFD&filename=" + article[1].upper()
    # The old /QK/ route was retired. Its last component is the numeric
    # article identifier used by the journal service (Wikidata P8925).
    if host in ("www.cqvip.com", "cqvip.com") and (article := CQVIP.fullmatch(value)):
        return "https://qikan.cqvip.com/Qikan/Article/Detail?id=" + article[1]
    if host == "ntrs.nasa.gov" and (report := NTRS.fullmatch(value)):
        return "https://ntrs.nasa.gov/citations/" + report[1]
    if host in ("aclanthology.org", "www.aclweb.org", "aclweb.org") and (match := ANTHOLOGY.fullmatch(value)):
        key = match[1].upper() if match[1][0].isalpha() else match[1]
        return f"https://aclanthology.org/{key}.pdf"
    # Some institutional repositories use a public IPv4 address.
    if m[1][-1].isdigit():
        try:
            if not ipaddress.ip_address(m[1]).is_global:
                return None
        except ValueError:
            return None
    return value


def reading_link(doi, pdf, oa, primary_pdf, landing, preprint=None, alternate=None, extra=None):
    """Return (url, is_open). A PDF alone does not imply free access."""
    arxiv = ARXIV.fullmatch(doi or "")
    if arxiv:
        return "https://arxiv.org/pdf/" + arxiv[1], True
    url = web_url(pdf)
    # The ACM Digital Library opened its archive in 2026. Some records
    # still point at its retired PDF gateway or a supplementary file.
    acm = ACM.fullmatch(doi or "")
    if url and not (acm and ("/ft_gateway.cfm" in url or "/action/downloadSupplement" in url)):
        return url, True
    arxiv = ARXIV.fullmatch(preprint or "")
    if arxiv:
        return "https://arxiv.org/pdf/" + arxiv[1], True
    if acm:
        return "https://dl.acm.org/doi/pdf/" + doi, True
    if acl := ACL.fullmatch(doi or ""):
        return "https://aclanthology.org/" + acl[1].upper() + ".pdf", True
    if rfc := RFC.fullmatch(doi or ""):
        return f"https://www.rfc-editor.org/rfc/rfc{rfc[1]}.html", True
    # Prefer full text in a known archive over an open publisher landing
    # page. Other duplicate records are only a fallback for this work.
    archive = web_url(extra)
    if archive and archive.startswith(("https://arxiv.org/pdf/", "https://pmc.ncbi.nlm.nih.gov/articles/PMC")):
        return archive, True
    url = web_url(oa) or web_url(alternate) or archive
    if url:
        return url, True
    # A primary PDF can require a subscription. Prefer the stable DOI over
    # another landing page if there is no file to link to.
    url = web_url(primary_pdf) or (None if doi else web_url(landing))
    if url and (ANTHOLOGY.fullmatch(url) or OPEN_PDF.fullmatch(url)):
        return "https://" + url.split("://", 1)[1], True
    return url, False


def repository_url(identifier):
    """Resolve known OAI record formats when the URL is just a home page."""
    key = (identifier or "").removeprefix("pmh:")
    # Handles are global, except for common local placeholders like 123456789.
    if m := re.search(r":((?:[1-9]\d{4}(?:\.\d+)?|20\.500\.\d+|10\.\d{4,9})/[\w.-]+)$", key):
        return "https://hdl.handle.net/" + m[1]
    if m := re.fullmatch(r"oai:publications\.jrc\.ec\.europa\.eu:(JRC\d+)", key):
        return "https://publications.jrc.ec.europa.eu/repository/handle/" + m[1]
    if m := re.fullmatch(r"oai:(cds\.cern\.ch|(?:hesso|xfel)\.tind\.io):(\d+)", key):
        return f"https://{m[1]}/record/{m[2]}"
    if m := re.fullmatch(r"oai:(eprints\.whiterose\.ac\.uk|researcharchive\.wintec\.ac\.nz):(\d+)", key):
        return f"https://{m[1]}/id/eprint/{m[2]}/"
    if m := re.fullmatch(r"oai:cdm15999\.contentdm\.oclc\.org:([\w-]+)/(\d+)", key):
        return f"https://contentdm.lib.byu.edu/digital/collection/{m[1]}/id/{m[2]}/"
    return None


def live_link(work):
    """Look beyond the snapshot's preferred locations for any remaining gaps."""
    copies = [work.get("best_oa_location"), work.get("primary_location"), *(work.get("locations") or [])]
    for is_open in (True, False):
        for field in ("pdf_url", "landing_page_url"):
            for loc in copies:
                if loc and bool(loc.get("is_oa")) == is_open:
                    url = web_url(loc.get(field))
                    if url:
                        return url, is_open
    url = web_url(work.get("doi"))
    for loc in copies:
        if loc and not url:
            url = repository_url(loc.get("id"))
    return url, False


def missing_links(ids, refresh, cache):
    """Reuse successful lookups offline. Only the explicit refresh contacts OpenAlex."""
    found = {}
    if not ids:
        return found
    for path in (ARCHIVED, cache):
        if not path.is_file():
            continue
        with path.open() as f:
            for line in f:
                try:
                    wid, url, is_open = json.loads(line)
                except ValueError:  # a previous refresh may have been interrupted
                    continue
                if wid in ids and (clean := web_url(url)):
                    found[wid] = (clean, is_open)
    todo = sorted(ids - found.keys())
    if refresh and todo:
        print(f"  checking {len(todo):,} missing links against OpenAlex", flush=True)
        cache.parent.mkdir(parents=True, exist_ok=True)
        with cache.open("a") as f:
            for start in range(0, len(todo), 100):
                batch = todo[start:start + 100]
                data, remaining = repair.fetch(batch, os.environ.get("OPENALEX_API_KEY"),
                                               "id,doi,best_oa_location,primary_location,locations")
                if not data:
                    print("  OpenAlex unavailable or rate limited, keeping search fallbacks")
                    break
                by_id = {repair.wid(w["id"]): w for w in data["results"]}
                merged = {repair.wid(m["id"]): repair.wid(m["merge_into_id"])
                          for m in data.get("meta", {}).get("merged_ids") or []}
                for wid in batch:
                    work = by_id.get(merged.get(wid, wid))
                    if work:
                        url, is_open = live_link(work)
                        if url:
                            found[wid] = (url, is_open)
                            f.write(json.dumps([wid, url, is_open]) + "\n")
                f.flush()
                if remaining is not None and remaining <= 25:
                    break
    return found


def mirror_files(raw):
    """Never publish a partial index while a resumable fetch is in progress."""
    manifest = raw / "manifest.json"
    if not manifest.exists():
        return []
    m = json.loads(manifest.read_text())
    paths = [raw / "links" / f"{i:04d}.parquet" for i, _ in enumerate(m.get("files") or m.get("entries", []))]
    return [str(p) for p in paths] if all(p.exists() for p in paths) else []


def targets(con, serve):
    # Read the ids actually served, so a copy of serve/ alone can be updated too.
    con.execute("create table papers(id bigint, doi varchar)")
    with closing(sqlite3.connect((serve / "papers.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("select oa, nullif(doi, '') from papers")
        while batch := rows.fetchmany(100_000):
            ids, dois = zip(*batch)
            con.register("batch_ids", pa.table({"id": ids, "doi": pa.array(dois, pa.string())}))
            con.execute("insert into papers select * from batch_ids")
            con.unregister("batch_ids")
    # A merged arXiv preprint may be the only free copy of a published work.
    # Other merges include reviews and different editions. Do not inherit their URLs.
    work = serve.parent / "work.duckdb"
    con.execute("create table merged(id bigint, canon bigint)")
    if work.exists():
        with duckdb.connect(str(work), read_only=True) as wk:
            con.register("aliases", wk.sql("select id, canon from merge_map").to_arrow_table())
            con.execute("insert into merged select * from aliases")
            con.unregister("aliases")
    # The corpus only merges well-cited duplicates. Allow an independently
    # indexed open copy only for an unambiguous, complete author and title
    # match. An arXiv preprint can precede the published paper.
    papers = serve.parent / "papers.parquet"
    con.execute("create table copies(id bigint, source bigint, doi varchar)")
    if papers.exists():
        con.execute("""
            insert into copies
            with works as (
                select id, nullif(doi, '') as doi, lower(title) as title, authors, year,
                       coalesce(doi, '') like '10.48550/arxiv.%' as arxiv
                from read_parquet(?)
                where len(title) >= 20 and n_authors > 0 and len(authors) = n_authors
                  and list_count(authors) = n_authors and not list_contains(authors, ''))
            select p.id, a.id, a.doi from works p join works a using (title, authors)
            where p.id <> a.id and not p.arxiv
              and ((a.arxiv and abs(p.year - a.year) <= 2)
                or (not a.arxiv and p.year = a.year and len(p.title) >= 30
                    and (p.doi is null or a.doi is null)))
            qualify count(*) over (partition by p.id, a.arxiv) = 1""", [str(papers)])
        con.execute("insert into merged select source, id from copies where doi like '10.48550/arxiv.%'")


def candidates(con, files):
    con.execute("create table checked(id bigint, url varchar)")
    if overrides.OPEN_COPIES:
        con.executemany("insert into checked values (?, ?)", list(overrides.OPEN_COPIES.items()))
    # Optional offline matches from refresh_copies.py. Key them by both
    # identifiers in case a later repair changes the publication DOI.
    con.execute("create table extra(id bigint, doi varchar, url varchar)")
    extra = RAW / "repair" / "copies.parquet"
    if extra.is_file():
        con.execute("insert into extra select id, doi, url from read_parquet(?)", [str(extra)])
    # Stream the full snapshot against the smaller map. In particular, never
    # build a hash table holding URLs for hundreds of millions of works.
    con.execute("set disabled_optimizers='join_order,build_side_probe_side'")
    con.execute("""
        create table locations as
        select l.id, nullif(l.doi, '') as doi, pdf_url, oa_url, primary_pdf, landing_url
        from read_parquet(?) l semi join (select id from papers union all select id from merged) t using (id)
        where pdf_url is not null or oa_url is not null or primary_pdf is not null or coalesce(l.doi, '') = ''
           or l.doi like '10.48550/arxiv.%'""", [files])
    con.execute("set disabled_optimizers=''")
    # A repair may have replaced a snapshot DOI belonging to a different
    # paper. A work id alone is not enough to trust that snapshot location.
    return con.execute("""
        with preprints as (
          select m.canon as id, min(l.doi) as preprint from locations l join merged m on m.id = l.id
          where l.doi like '10.48550/arxiv.%' group by m.canon having count(distinct l.doi) = 1),
        alternates as (
          select d.id, coalesce(l.pdf_url, l.oa_url) as url from locations l
          join copies d on d.source = l.id and d.doi is not distinct from l.doi
          where coalesce(d.doi, '') not like '10.48550/arxiv.%')
        select p.id, p.doi, coalesce(c.url, l.pdf_url), l.oa_url,
               l.primary_pdf, l.landing_url, a.preprint, alt.url, e.url
        from papers p
        left join locations l on l.id = p.id and l.doi is not distinct from p.doi
        left join preprints a on a.id = p.id
        left join checked c on c.id = p.id
        left join extra e on e.id = p.id and e.doi is not distinct from p.doi
        left join alternates alt on alt.id = p.id
        where p.doi is null or p.doi like '10.48550/arxiv.%' or p.doi like '10.1145/%'
           or p.doi like '10.18653/v1/%' or p.doi like '10.17487/rfc%'
           or l.pdf_url is not null or l.oa_url is not null or l.primary_pdf is not null
           or a.preprint is not null or c.url is not null or alt.url is not null or e.url is not null
        order by p.id""")


def build_links(serve, files, refresh=False):
    """Atomically publish an index, including when upgrading a live map."""
    name = serve.parent.name
    print(f"{name}: matching reading links", flush=True)
    with TemporaryDirectory(dir=serve.parent) as temp:
        path = Path(temp) / "links.sqlite"
        counts = dict(open=0, source=0, search=0)
        missing = set()
        with duckdb.connect(config={"temp_directory": temp, "memory_limit": "4GB", "threads": 6}) as con, \
                closing(sqlite3.connect(path)) as db:
            targets(con, serve)
            total = con.execute("select count(*) from papers").fetchone()[0]
            db.executescript("""
              pragma journal_mode=off; pragma synchronous=off;
              create table links(oa integer primary key, url text not null, is_open integer not null);
            """)
            rows = candidates(con, files)
            while batch := rows.fetchmany(50_000):
                links = []
                for wid, doi, *locations in batch:
                    url, is_open = reading_link(doi, *locations)
                    if url:
                        links.append((wid, url, is_open))
                        counts["open" if is_open else "source"] += 1
                    elif not doi:
                        missing.add(wid)
                db.executemany("insert into links values (?, ?, ?)", links)
            extra = missing_links(missing, refresh, RAW / "repair" / "links.jsonl")
            for wid, (url, is_open) in extra.items():
                db.execute("insert into links values (?, ?, ?)", (wid, url, is_open))
                counts["open" if is_open else "source"] += 1
            counts["search"] = len(missing) - len(extra)
            db.commit()
        counts["doi"] = total - sum(counts.values())
        path.replace(serve / "links.sqlite")
    print(f"{name}: {total:,} papers, " + ", ".join(f"{n:,} {k}" for k, n in counts.items()), flush=True)
    return counts


def main():
    ap = argparse.ArgumentParser()
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--name", default="cs")
    which.add_argument("--all", action="store_true", help="update every built map")
    ap.add_argument("--refresh-missing", action="store_true", help="ask OpenAlex for alternate locations for remaining gaps")
    args = ap.parse_args()
    files = mirror_files(RAW)
    if not files:
        raise SystemExit("Missing link files. Run pipeline/fetch_openalex.py --links-only first.")
    build = Path(os.environ.get("PAPERS_BUILD", ROOT / "data" / "build"))
    maps = sorted(build.glob("*/serve/papers.sqlite")) if args.all else [build / args.name / "serve" / "papers.sqlite"]
    if not maps or not all(path.exists() for path in maps):
        raise SystemExit("No matching baked map. Run pipeline/bake.py first.")
    for path in maps:
        build_links(path.parent, files, args.refresh_missing)


if __name__ == "__main__":
    main()
