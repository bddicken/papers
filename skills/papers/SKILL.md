---
name: papers
description: Navigate local OpenAlex citation graphs via the Papers MCP server. Use when finding canonical or seminal papers, tracing citation lineage (ancestors and follow-up work), expanding related work by co-citation or shared references, comparing yearly citation trajectories, or resolving open-access reading links.
---

Use the `papers` MCP tools to ground research in the local citation graph (up to 28.27M map entries across CS and engineering maps, zero API limits).

## Scope and boundaries

`papers` indexes paper metadata, reading links, and citation graphs from a static OpenAlex snapshot. It stores **titles and authors only** (no abstracts, no full text) and does not include preprints published after the snapshot date.

Pair it with full-text or live-search tools when needed:
- Use `papers` to find canonical landmarks, trace multi-hop ancestry and descendants, expand past keyword mismatch via co-citation, verify whether an idea is still active, and resolve open-access URLs.
- Hand the resulting `links.open_access_url` or `links.doi_url` to a PDF reader or web fetcher to inspect claims, proofs, or numbers.
- Use live arXiv/web search for preprints published after `lastYear` in `list_maps`.

## Research workflow

Run these steps in order until you have a verified reading list with reading links.

### 1. Orient on installed maps
Call `list_maps` once to see installed map names (`cs`, `aero`, `civil`, `biomed`, `ee`), snapshot `lastYear`, and the default map's `groups`. For any non-default map, call `list_maps({ map })` to inspect its research `groups` and year range. Completion: you know the target `map` and valid `group` names or IDs.

### 2. Anchor seed papers
Find 1 to 5 high-signal seed papers:
- Known paper, author, DOI, or OpenAlex ID: call `search_papers`. Keep keyword queries short (2 to 5 distinctive title or author words), since FTS5 matches `title` and `authors` only.
- Field survey or landmarks: call `discover_papers` with `kind`:
  - `top`: all-time highest cited landmarks
  - `hot`: highest citations over the last three years
  - `classic`: at least 25 years old and still heavily cited recently
  - `enduring`: slow burns that took 15+ years to reach half their citations
  - `flash`: rapid burst within 3 years that then faded

Completion: you have at least one verified seed `pid` and its `map`. Always pass `map` alongside every `pid` in follow-up calls because `pid` values are map-local.

### 3. Expand beyond keyword matches
Keyword search misses synonyms and later renamings. Expand through the graph:
- Call `get_lineage` on key seeds to trace foundational ancestors (`back_depth` 0 to 5, default 4) and highest-impact follow-up papers (`forward_depth` 0 to 4, default 3).
- Call `related_papers` with 1 to 10 seed `pids` to surface papers strongly linked by **co-citation** (cited alongside your seeds by later work) and **bibliographic coupling** (sharing references with your seeds). Counts are bounded top-cited samples (`sampled: true`), so use them for discovery and ranking rather than exact corpus totals.
- Call `get_citations` (`direction: "refs"` or `"cited"`) with `offset`/`limit` when you need deeper citation lists beyond the top 15 returned by `get_paper`.

Completion: candidate set covers foundational origins, current follow-up work, and co-cited peers.

### 4. Verify standing and trajectory
For shortlisted papers, call `get_paper` (for full metadata, venue, `fwci`, and `links`) and `citation_history` (to compare up to 50 papers side by side):
- `recent_share` (`0` to `1`): fraction of citations arriving in the last three years. High values indicate active adoption for older papers; papers under three years old naturally have `recent_share` near `1`.
- `half_life_years`: years after publication until half of total citations arrived (`null` if unavailable).
- Watch for partial final-year counts at `lastYear`, and note that textbook records can carry older edition splits.

Completion: every recommended paper has verified publication year, venue, citation count, trajectory, and role (foundational, active follow-up, or peer).

### 5. Hand off to full text
Prefer `links.open_access_url` first, then `links.doi_url` or `links.source_url`, and fall back to `links.scholar_url` when no direct copy is known. Read the full text before citing specific experimental numbers, theorems, or implementation details.

## Tool quick reference

| Tool | Purpose | Key inputs |
| --- | --- | --- |
| `list_maps` | Installed maps, snapshot range, research groups | `map?` |
| `search_papers` | Title/author FTS5, DOI, or OpenAlex `W...` lookup | `query`, `map?`, `limit?` |
| `get_paper` | Metadata, reading `links`, history, top refs & cited | `pid?` / `doi?` / `openalex_id?`, `map?` |
| `get_citations` | Paginated references or citing papers | `pid`, `direction` (`refs`/`cited`), `map?`, `offset?`, `limit?` |
| `get_lineage` | Multi-hop ancestry and follow-up DAG | `pid`, `map?`, `back_depth?`, `forward_depth?` |
| `discover_papers` | Curated landmarks by kind, group, and years | `kind?`, `group?`, `map?`, `from_year?`, `to_year?`, `limit?` |
| `related_papers` | Sampled co-citation and bibliographic coupling expansion | `pids` (1..10), `mode?`, `map?`, `limit?` |
| `citation_history` | Batch yearly citation curves | `pids` (1..50), `map?` |
