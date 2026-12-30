// bun test tools/paperLinks.test.ts
import { expect, test } from "bun:test";
import { paperLinks } from "../web/src/paperLinks";

const paper = { title: "A & B: why? #1", doi: "10.1234/example", oa: 1234567890 };
const open = { is_open: 1, url: "https://repository.example/read.pdf" };

test("an open copy comes first, keeping distinct DOI and discovery links", () => {
  const links = paperLinks({ ...paper, location: open });
  expect(links.map((l) => l.label)).toEqual(["Read paper", "DOI", "Scholar", "OpenAlex"]);
  expect(links.map((l) => l.href)).toEqual([
    open.url,
    "https://doi.org/10.1234/example",
    "https://scholar.google.com/scholar?q=A%20%26%20B%3A%20why%3F%20%231",
    "https://openalex.org/W1234567890",
  ]);
});

test("a free copy at the DOI is only offered once", () => {
  const location = { ...open, url: "https://dx.doi.org/10.1234/EXAMPLE" };
  expect(paperLinks({ ...paper, location }).map((l) => l.label)).toEqual(["Read paper", "Scholar", "OpenAlex"]);
  const doi = "10.1234/file#1";
  const links = paperLinks({ ...paper, doi, location: { ...open, url: `http://doi.org/${doi}` } });
  expect(links[0].href).toBe("https://doi.org/10.1234/file%231");
  expect(links).toHaveLength(3);
});

test("repository links can identify a specific paper with a URL fragment", () => {
  const url = "https://repository.example/#/articles/123";
  expect(paperLinks({ ...paper, location: { ...open, url } })[0].href).toBe(url);
});

test("source pages and DOI-only maps do not promise free access", () => {
  const location = { url: "https://library.example/record/8", is_open: 0 };
  const [source] = paperLinks({ ...paper, location, doi: null });
  expect(source.label).toBe("Source page");
  expect(source.href).toBe(location.url);
  expect(paperLinks(paper)[0].label).toBe("Paper page");
  const [doi] = paperLinks({ ...paper, doi: "10.1234/file%28a%29?b#" });
  expect(doi.href).toBe("https://doi.org/10.1234/file%28a%29%3Fb%23");
});

test("every paper still has a clearly labelled search and a record", () => {
  for (const doi of [null, "", "invalid"]) {
    const links = paperLinks({ ...paper, doi, location: null });
    expect(links.map((l) => l.label)).toEqual(["Find on Scholar", "OpenAlex"]);
    expect(new URL(links[0].href).searchParams.get("q")).toBe(paper.title);
  }
});

test("untrusted and malformed locations fall back to the DOI", () => {
  for (const url of ["javascript:alert(1)", "data:text/html,foo", "//bad.example/p", "https://", "https://user@bad.example/p", "https://example.org/"]) {
    const links = paperLinks({ ...paper, location: { ...open, url } });
    expect(links[0].href).toBe("https://doi.org/10.1234/example");
  }
});
