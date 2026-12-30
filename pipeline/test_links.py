"""Offline reading-link tests. Run with .venv/bin/python pipeline/test_links.py."""
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from fetch_openalex import source_pages, transform_links
from links import ARCHIVED, build_links, live_link, mirror_files, missing_links, reading_link, targets, web_url
from refresh_copies import archives, outside_map, publish


class ReadingLinks(unittest.TestCase):
    def test_snapshot(self):
        rows = [{
            "id": f"https://openalex.org/W{i}",
            "doi": "https://doi.org/10.1234/example",
            "is_paratext": i == 2,
            "is_xpac": i == 3,
            "best_oa_location": {"pdf_url": "https://repo.example/p.pdf", "landing_page_url": "https://repo.example/p"},
            "primary_location": {"pdf_url": None, "landing_page_url": "https://publisher.example/p"},
            "locations": [{"is_oa": True, "pdf_url": "https://repo.example/alternate.pdf"}],
        } for i in range(1, 4)]
        snapshot = pa.Table.from_pylist(rows)
        self.assertEqual(transform_links(snapshot).to_pylist(), [{
            "id": 1, "doi": "10.1234/example", "pdf_url": "https://repo.example/p.pdf",
            "oa_url": "https://repo.example/p", "primary_pdf": None, "landing_url": "https://publisher.example/p",
        }])
        rows[0]["best_oa_location"]["pdf_url"] = None
        rows[0]["locations"].insert(0, {"is_oa": False, "pdf_url": "https://publisher.example/paid.pdf"})
        rows[1].update(is_paratext=False, locations=None, best_oa_location=None)
        rows[2].update(is_xpac=False, locations=[{"is_oa": False, "pdf_url": "https://publisher.example/file.pdf"}],
                       best_oa_location=None)
        snapshot = pa.Table.from_pylist(rows, schema=snapshot.schema)
        self.assertEqual(transform_links(snapshot)["pdf_url"].to_pylist(),
                         ["https://repo.example/alternate.pdf", None, None])
        self.assertEqual(transform_links(snapshot.slice(0, 0)).num_rows, 0)

    def test_prefer_repository_to_obsolete_index(self):
        old = "http://citeseerx.ist.psu.edu/viewdoc/summary?doi=10.1.1.123.456"
        src = "https://publisher.example/item"
        pdf = "https://university.example/article.pdf"
        pages = [{"landing_page_url": url} for url in [old, src, pdf]]
        primary = pa.chunked_array([[old, src], [old, None]])
        locations = pa.chunked_array([[pages, pages, [pages[0]], None]])
        self.assertEqual(source_pages(primary, locations).to_pylist(), [pdf, src, old, None])

    def test_url_policy(self):
        for value in [None, "", "javascript:alert(1)", "https://bad.example", "http://u@bad.example/a",
                      "https://127.0.0.1/a", "http://bad.example:99999/a", "http://bad.example/a\nb",
                      "https://publisher.example/.", "http://pqdtopen.proquest.com/#viewpdf?dispub=123",
                      "ftp://bad.example/record", "192.168.0.1:8080/record"]:
            self.assertIsNone(web_url(value))
        self.assertEqual(web_url("repo.example/record"), "https://repo.example/record")
        self.assertEqual(web_url("repo.example:8080/handle/123"), "http://repo.example:8080/handle/123")
        self.assertEqual(web_url("http://en.cnki.com.cn/Article_en/CJFDTOTAL-JSJC200708049.htm"),
                         "https://oversea.cnki.net/kcms/detail/detail.aspx?dbcode=CJFD&filename=JSJC200708049")
        self.assertEqual(web_url("https://ntrs.nasa.gov/search.jsp?R=19860001157"),
                         "https://ntrs.nasa.gov/citations/19860001157")
        self.assertEqual(web_url("http://www.cqvip.com/QK/90158X/200501/11847868.html"),
                         "https://qikan.cqvip.com/Qikan/Article/Detail?id=11847868")
        self.assertEqual(web_url(" https://repo.example/a?b=1&amp;c=2 "), "https://repo.example/a?b=1&c=2")
        self.assertEqual(reading_link(None, "data:bad", "https://repo.example/p", None, None),
                         ("https://repo.example/p", True))
        self.assertEqual(reading_link(None, None, None, "https://publisher.example/p.pdf", None),
                         ("https://publisher.example/p.pdf", False))
        self.assertEqual(reading_link("10.48550/arXiv.cs/9901001", None, None, None, None),
                         ("https://arxiv.org/pdf/cs/9901001", True))

    def test_publisher_identifiers(self):
        for doi, url in [
            ("10.1145/1961189.1961199", "https://dl.acm.org/doi/pdf/10.1145/1961189.1961199"),
            ("10.18653/v1/n19-1423", "https://aclanthology.org/N19-1423.pdf"),
            ("10.17487/rfc0019", "https://www.rfc-editor.org/rfc/rfc19.html"),
        ]:
            self.assertEqual(reading_link(doi, None, None, None, None), (url, True))
        self.assertEqual(reading_link("10.1145/0000000.0000000", None, None, None, None), (None, False))
        for page, pdf in [
            ("http://www.aclweb.org/anthology/E/E12/E12-1036.pdf", "https://aclanthology.org/E12-1036.pdf"),
            ("https://aclanthology.org/2009.iwslt-evaluation.15/", "https://aclanthology.org/2009.iwslt-evaluation.15.pdf"),
            ("http://ceur-ws.org/Vol-72/090%20Paper.pdf", "https://ceur-ws.org/Vol-72/090%20Paper.pdf"),
        ]:
            self.assertEqual(reading_link(None, None, None, None, page), (pdf, True))
        decoy = "http://not.ceur-ws.org/Vol-1/paper.pdf"
        self.assertEqual(reading_link(None, None, None, None, decoy), (decoy, False))

    def test_archive_matches(self):
        with TemporaryDirectory() as tmp, duckdb.connect() as con:
            base = Path(tmp)
            papers = base / "papers.parquet"
            pmc = base / "pmc.csv"
            arxiv = base / "arxiv.parquet"
            pq.write_table(pa.table({
                "id": [1, 2, 3, 4, 5, 6], "doi": [f"10.1234/a{i}" for i in range(1, 6)] + [None],
                "title": ["Only one live article", "Embargoed", "More than one copy",
                          "Évaluation: a study", "The wrong paper", "PubMed only"],
            }), papers)
            pmc.write_text("DOI,PMCID,PMID,Release Date\n10.1234/A1,PMC42,11,live\n10.1234/a2,PMC43,12,2029-03-01\n"
                           "10.1234/a3,PMC44,13,live\n10.1234/a3,PMC45,14,live\n,PMC46,15,live\n")
            files = base / "links.parquet"
            pq.write_table(pa.table({
                "id": [6], "doi": pa.nulls(1, pa.string()), "landing_url": ["https://pubmed.ncbi.nlm.nih.gov/15/"],
                "pdf_url": pa.nulls(1, pa.string()), "oa_url": pa.nulls(1, pa.string()),
            }), files)
            pq.write_table(pa.table({
                "id": ["2402.10001", "2402.10002", "2402.10003", "2402.10004"],
                "doi": ["10.1234/a4", "10.1234/a5", "10.1234/a3", "10.1234/a3"],
                "title": ["évaluation a study", "A different title", "More than one copy", "More than one copy"],
            }), arxiv)
            archives(con, [str(papers)], str(pmc), [str(arxiv)], [str(files)])
            result = base / "copies.parquet"
            self.assertEqual(publish(con, result), 3)
            table = pq.read_table(result)
            self.assertEqual(sorted(zip(table["id"].to_pylist(), table["url"].to_pylist())), [
                (1, "https://pmc.ncbi.nlm.nih.gov/articles/PMC42/"), (4, "https://arxiv.org/pdf/2402.10001"),
                (6, "https://pmc.ncbi.nlm.nih.gov/articles/PMC46/"),
            ])

    def test_copy_outside_map(self):
        with TemporaryDirectory() as tmp, duckdb.connect() as con:
            base = Path(tmp)
            title = "Unique paper title from a different research field"
            papers = pa.table({"id": [1], "doi": ["10.1234/published"], "year": [2017], "title": [title],
                               "authors": [["A", "B"]], "n_authors": [2]})
            others = pa.table({"id": [2, 3, 4], "doi": pa.nulls(3, pa.string()), "year": [2017, 2017, 2018],
                               "title": [title.upper(), title, title], "authors": [["A", "B"], ["A"], ["A", "B"]],
                               "n_authors": [2, 1, 2]})
            urls = pa.table({"id": [2], "doi": pa.nulls(1, pa.string()), "pdf_url": ["https://repo.example/p.pdf"],
                             "oa_url": pa.nulls(1, pa.string())})
            paths = [str(base / (name + ".parquet")) for name in ("papers", "works", "links")]
            for table, dest in zip((papers, others, urls), paths):
                pq.write_table(table, dest)
            con.execute("create table matches(id bigint, doi varchar, url varchar, priority integer)")
            outside_map(con, *[[p] for p in paths])
            self.assertEqual(con.execute("select id, doi, url from matches").fetchall(),
                             [(1, "10.1234/published", "https://repo.example/p.pdf")])

    def test_retired_records_work_without_a_local_cache(self):
        rows = [json.loads(line) for line in ARCHIVED.read_text().splitlines()]
        expected = {wid: (url, is_open) for wid, url, is_open in rows}
        self.assertEqual(len(rows), len(expected))
        for wid, url, is_open in rows:
            self.assertIsInstance(wid, int)
            self.assertIsInstance(is_open, bool)
            self.assertEqual(web_url(url), url)
        with TemporaryDirectory() as tmp:
            cache = Path(tmp) / "links.jsonl"
            self.assertEqual(missing_links(set(expected), False, cache), expected)
            self.assertEqual(missing_links({2796870986}, False, cache),
                             {2796870986: ("https://doi.org/10.1016/j.entcs.2006.03.004", True)})
            self.assertFalse(cache.exists())

    def test_live_locations_are_opt_in_and_cached(self):
        answer = {
            "meta": {"merged_ids": [{"id": "https://openalex.org/W1", "merge_into_id": "https://openalex.org/W2"}]},
            "results": [{"id": "https://openalex.org/W2", "locations": [
                {"landing_page_url": "https://repo.example/record", "is_oa": False},
                {"pdf_url": "https://repo.example/paper.pdf", "is_oa": True},
            ]}],
        }
        with TemporaryDirectory() as tmp, patch("repair.fetch", return_value=(answer, 500)) as fetch:
            cache = Path(tmp) / "links.jsonl"
            self.assertEqual(missing_links({1, 3}, False, cache), {})
            fetch.assert_not_called()
            expected = {1: ("https://repo.example/paper.pdf", True)}
            self.assertEqual(missing_links({1, 3}, True, cache), expected)
            with cache.open("a") as f:
                f.write("[3, ")
            self.assertEqual(missing_links({1, 3}, False, cache), expected)
            fetch.assert_called_once()

    def test_repository_record_fallback(self):
        for key, expected in [
            ("pmh:oai:https://open.metu.edu.tr:11511/101946", "https://hdl.handle.net/11511/101946"),
            ("pmh:oai:publications.jrc.ec.europa.eu:JRC57493",
             "https://publications.jrc.ec.europa.eu/repository/handle/JRC57493"),
            ("oai:cdm15999.contentdm.oclc.org:univarch/33578",
             "https://contentdm.lib.byu.edu/digital/collection/univarch/id/33578/"),
            ("pmh:oai:localhost:123456789/39672", None),
            ("pmh:oai:example.org:univarch/12", None),
        ]:
            loc = {"id": key, "landing_page_url": "https://conference.example/", "is_oa": True}
            self.assertEqual(live_link({"locations": [loc]}), (expected, False))

    def test_separate_copies_must_agree(self):
        title = "One and only one unambiguous publication with this title"
        with TemporaryDirectory() as folder, duckdb.connect() as con:
            root = Path(folder)
            (root / "serve").mkdir()
            with closing(sqlite3.connect(root / "serve/papers.sqlite")) as db:
                db.execute("create table papers(oa integer, doi text)")
            # 1 and 2 agree. 3 is from another year and 4 has missing authors.
            # 5, 6 and 7 have three possible versions, so none is used.
            pq.write_table(pa.table({
                "id": list(range(1, 8)), "doi": ["10.1234/a"] + [None] * 6,
                "title": [title, title.upper(), title, title] + [title + " (part 2)"] * 3,
                "authors": [["A"]] * 7, "n_authors": [1, 1, 1, 2, 1, 1, 1],
                "year": [2020, 2020, 2019, 2020, 2020, 2020, 2020],
            }), root / "papers.parquet")
            targets(con, root / "serve")
            self.assertEqual(con.execute("select id, source from copies order by id").fetchall(), [(1, 2), (2, 1)])

    def test_backfill(self):
        with TemporaryDirectory() as folder, patch("links.RAW", Path(folder)):
            root = Path(folder)
            serve = root / "serve"
            serve.mkdir()
            (root / "links").mkdir()
            (root / "manifest.json").write_text(json.dumps({"files": [{}]}))
            self.assertFalse(mirror_files(root))
            papers = [
                (1, "10.1234/one"), (2, None), (3, "10.1234/repaired"), (4, ""),
                (5, "10.1234/five"), (6, "10.48550/arxiv.1706.03762"), (7, None),
            ]
            with closing(sqlite3.connect(serve / "papers.sqlite")) as db:
                db.execute("create table papers(oa integer, doi text)")
                db.executemany("insert into papers values (?, ?)", papers)
                db.commit()
            with duckdb.connect(str(root / "work.duckdb")) as con:
                con.execute("create table merge_map as select 8 as id, 5 as canon")
            # Only 2 and 6 match. Record 7 has the same title but a different author.
            pq.write_table(pa.table({
                "id": [2, 6, 7], "doi": [None, papers[5][1], None],
                "title": ["The same sufficiently long title"] * 3,
                "authors": [["A"], ["A"], ["B"]], "n_authors": [1] * 3, "year": [2017, 2018, 2017],
            }), root / "papers.parquet")
            pq.write_table(pa.table({
                "id": [1, 3, 4, 6, 7, 8],
                "doi": ["10.1234/one", "10.1234/stale", None, papers[5][1], None, "10.48550/arxiv.1234.5678"],
                "pdf_url": ["https://repo.example/one.pdf", "https://repo.example/stale.pdf"] + [None] * 4,
                "oa_url": ["https://repo.example/one"] + [None] * 5,
                "primary_pdf": pa.nulls(6, pa.string()),
                "landing_url": [None, None, "https://lib.example/item", None, "javascript:bad", None],
            }), root / "links/0000.parquet")
            files = mirror_files(root)
            for _ in range(2):
                self.assertEqual(build_links(serve, files), {"open": 4, "source": 1, "doi": 1, "search": 1})
            with closing(sqlite3.connect(serve / "links.sqlite")) as db:
                self.assertEqual(db.execute("select * from links order by oa").fetchall(), [
                    (1, "https://repo.example/one.pdf", 1),
                    (2, "https://arxiv.org/pdf/1706.03762", 1),
                    (4, "https://lib.example/item", 0),
                    (5, "https://arxiv.org/pdf/1234.5678", 1),
                    (6, "https://arxiv.org/pdf/1706.03762", 1),
                ])
            # A standalone copy of serve/ also works, without either build file.
            (root / "work.duckdb").unlink()
            (root / "papers.parquet").unlink()
            self.assertEqual(build_links(serve, files), {"open": 2, "source": 1, "doi": 2, "search": 2})
            (root / "repair").mkdir()
            pq.write_table(pa.table({"id": [3, 5], "doi": ["10.1234/stale", "10.1234/five"],
                                     "url": ["https://repo.example/stale", "https://repo.example/five"]}),
                           root / "repair/copies.parquet")
            self.assertEqual(build_links(serve, files), {"open": 3, "source": 1, "doi": 1, "search": 2})


if __name__ == "__main__":
    unittest.main()
