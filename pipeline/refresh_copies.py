"""Optional bulk lookup of open copies beyond each map's OpenAlex records.

Run after corpus.py and before links.py or bake.py. Only the matched links
are retained. All external requests here are for metadata, never paper text.

    .venv/bin/python pipeline/refresh_copies.py
"""
import os
import shutil
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from links import RAW, ROOT, mirror_files

PMC = "https://ftp.ncbi.nlm.nih.gov/pub/pmc/PMC-ids.csv.gz"
# Pin the CC0 metadata mirror to the release closest to our OpenAlex snapshot.
# DuckDB range-reads only the identifier, DOI and title, skipping abstracts.
ARXIV = ("https://huggingface.co/datasets/librarian-bots/arxiv-metadata-snapshot/resolve/"
         "c428226b689a0e17db2cd55265133b9eca15d97f/data/train-{:05d}-of-00011.parquet")


def archives(con, papers, pmc, arxiv, files=None):
    """Require live PMC articles and unambiguous identifiers in each archive."""
    con.execute("""
        create temp table live as select lower(doi) as doi, pmid, pmcid
        from read_csv(?, all_varchar=true, quote='"', escape='"')
        where "Release Date" = 'live' and regexp_full_match(pmcid, 'PMC[0-9]+')""", [pmc])
    con.execute(r"""
        create table arxiv as
        select lower(doi) as doi, min(id) as preprint, min(title) as title
        from read_parquet(?)
        where regexp_full_match(id, '\d{4}\.\d{4,5}|[a-z-]+/\d{7}') and doi is not null
        group by lower(doi) having count(distinct id) = 1""", [arxiv])
    # arXiv DOIs are author-supplied. Check the title too, allowing changes
    # in case, punctuation and whitespace between preprint and publication.
    con.execute(r"""
        create macro title_key(t) as regexp_replace(lower(t), '[^\p{L}\p{N}]', '', 'g');
        create table matches(id bigint, doi varchar, url varchar, priority integer)""")
    con.execute("""
        insert into matches
        with pmc as (
          select doi, min(pmcid) as pmcid from live where doi is not null
          group by doi having count(distinct pmcid) = 1)
        select p.id, p.doi, 'https://pmc.ncbi.nlm.nih.gov/articles/' || a.pmcid || '/', 1
        from read_parquet(?) p join pmc a on p.doi = a.doi""", [papers])
    if files:
        # Older articles can have a PubMed record but no DOI. A PMID alone
        # identifies an abstract, so require a matching live full text in PMC.
        con.execute(r"""
            create temp table pubmed as
            select id, regexp_extract(landing_url, '^https?://pubmed\.ncbi\.nlm\.nih\.gov/(\d+)/?$', 1) as pmid
            from read_parquet(?) where nullif(doi, '') is null and contains(landing_url, 'pubmed.ncbi.nlm.nih.gov/')
              and pdf_url is null and oa_url is null""", [files])
        con.execute("""
            insert into matches
            with pmc as (
              select p.id, min(a.pmcid) as pmcid from live a join pubmed p using (pmid)
              where p.pmid <> '' group by p.id having count(distinct a.pmcid) = 1)
            select p.id, null, 'https://pmc.ncbi.nlm.nih.gov/articles/' || a.pmcid || '/', 1
            from read_parquet(?) p join pmc a using(id) where nullif(p.doi, '') is null""", [papers])
    con.execute("drop table live")
    con.execute("""
        insert into matches
        select p.id, p.doi, 'https://arxiv.org/pdf/' || a.preprint, 2
        from read_parquet(?) p join arxiv a on p.doi = a.doi
        where title_key(p.title) = title_key(a.title) and len(title_key(p.title)) >= 10""", [papers])


def outside_map(con, papers, works, files):
    """Find open copies indexed under a separate work id, even in another field."""
    # The hash narrows a 320M-row scan. Verify every match against the actual
    # title and complete author list before accepting any link.
    con.execute("set disabled_optimizers='join_order,build_side_probe_side'")
    con.execute("""
        create temp table keys as
        select hash(lower(title), authors) as k, id, year from read_parquet(?)
        where len(title) >= 20 and n_authors > 0 and len(authors) = n_authors
          and list_count(authors) = n_authors and not list_contains(authors, '')""", [papers])
    con.execute("""
        create temp table possible as
        select t.id, w.id as source, w.doi, w.year, w.title, w.authors
        from read_parquet(?) w join keys t on hash(lower(w.title), w.authors) = t.k
        where w.id <> t.id and abs(w.year - t.year) <= 2 and len(w.authors) = w.n_authors""", [works])
    con.execute("drop table keys")
    con.execute("""
        create temp table copies as
        with exact as (
          select distinct p.id, nullif(p.doi, '') as doi, a.source, a.doi as source_doi
          from read_parquet(?) p join possible a using (id)
          where lower(p.title) = lower(a.title) and p.authors = a.authors
            and (a.doi like '10.48550/arxiv.%' or
                 (p.year = a.year and len(p.title) >= 30 and (p.doi is null or a.doi is null))))
        select * from exact qualify count(*) over (partition by id) = 1""", [papers])
    con.execute("""
        insert into matches
        select d.id, d.doi, coalesce(l.pdf_url, l.oa_url), 3
        from read_parquet(?) l join copies d on d.source = l.id and d.source_doi is not distinct from l.doi
        where l.pdf_url is not null or l.oa_url is not null""", [files])
    con.execute("set disabled_optimizers=''")


def publish(con, dest):
    # Prefer the archived publication over a preprint or separately indexed copy.
    rows = con.execute("""
        copy (select id, doi, arg_min(url, priority) as url from matches group by id, doi)
        to ? (format parquet, compression zstd)""", [str(dest)]).fetchone()
    return rows[0]


def main():
    build = Path(os.environ.get("PAPERS_BUILD", ROOT / "data" / "build"))
    papers = [str(f) for f in sorted(build.glob("*/papers.parquet"))]
    if not papers:
        raise SystemExit("Run corpus.py first to select the papers for at least one map.")
    out = RAW / "repair"
    out.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=out) as tmp, duckdb.connect(
            config={"memory_limit": "4GB", "threads": 5, "temp_directory": tmp,
                    "preserve_insertion_order": False}) as con:
        pmc = Path(tmp) / "PMC-ids.csv.gz"
        print("Matching PubMed Central and arXiv identifiers", flush=True)
        with urllib.request.urlopen(PMC, timeout=120) as response, pmc.open("wb") as f:
            shutil.copyfileobj(response, f)
        files = mirror_files(RAW)
        archives(con, papers, str(pmc), [ARXIV.format(i) for i in range(11)], files)
        works = [str(RAW / "works" / Path(f).name) for f in files]
        if works and all(Path(f).is_file() for f in works):
            print("Checking other fields for matching open copies", flush=True)
            outside_map(con, papers, works, files)
        dest = Path(tmp) / "copies.parquet"
        count = publish(con, dest)
        dest.replace(out / dest.name)
        print(f"Cached {count:,} archive and other open-copy matches. Run pipeline/links.py --all to apply.")


if __name__ == "__main__":
    main()
