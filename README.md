# Papers

Explore 13.6 million computer science papers and 115 million citation links from [OpenAlex](https://openalex.org/). Each stream follows a research area. Newer papers appear higher up, and larger dots have more citations.

![Atlas view of computer science papers grouped by research area, with lines connecting papers to the work they cite](docs/atlas.png)

*Choose **Atlas** in the top-right style menu for this view. Press `[` or `]` to switch between Atlas and Tide.*

Search for a paper and click its dot to see what it cites and who cited it. **Read paper** opens a free copy when one is known. Otherwise, follow the publication or source link, or look for a copy on Scholar. Drag across empty space to zoom in. Press `0` to return to the full map.

## Get the full dataset

The [data release](https://github.com/bddicken/papers/releases/tag/maps-2026-10-14-v1)
contains **all five maps** with 28,271,071 entries across computer science,
aerospace, civil, biomedical and electrical engineering. It includes corrected
paper records, reading links, citation graphs and search indexes. Full texts
stay on the publishers' and repositories' sites.

The maps are an **18.15 GB download** separate from the code. Allow **40 GB
free** for installation. You need [Bun](https://bun.sh/) and `tar` on macOS
or Linux. No login or API key is required.

On a new system, clone the repository first.

```sh
git clone https://github.com/bddicken/papers.git
cd papers
```

From the repository root, install all five maps and start the app.

```sh
./setup.sh --prebuilt
./start.sh
```

Open [localhost:4600](http://localhost:4600). On later visits, just run `./start.sh`.
If interrupted, rerun `./setup.sh --prebuilt` to reuse verified downloads and
installed maps. For computer science alone, use `./setup.sh --prebuilt cs`
(8.52 GB download, 25 GB free). If the release is unavailable, you can
[build all five maps from OpenAlex](#build-from-public-openalex).

## Build from public OpenAlex

The [setup script](setup.sh) can also read the public
[OpenAlex file list](https://openalex.s3.amazonaws.com/data/parquet/works/manifest.json)
and download the columns needed to build the maps yourself. This takes several
hours and requires Python 3.9+ with `venv`. Choose one command.

```sh
./setup.sh --all            # build all five maps, allow 130 GB free
./setup.sh                  # build just computer science, allow 100 GB free
./setup.sh --download-only  # only the shared source data, about 60 GB on disk
```

After building a map, run `./start.sh`. Counts and links
can differ from the corrected release. See the guide for
[individual downloads](docs/guide.md#install-the-finished-maps),
[custom builds](docs/guide.md#rebuild-the-data) and
[reading links](docs/guide.md#add-reading-links-to-existing-maps).

## Use with AI agents (MCP and skill)

The repository includes a zero-dependency stdio [MCP](https://modelcontextprotocol.io/)
server (`server/mcp.ts`) and an agent skill (`skills/papers/SKILL.md`) over the
same local maps. Point any MCP client at `bun server/mcp.ts` after installing
one or more maps. See [the guide](docs/guide.md#use-with-ai-agents) for client
configuration and available tools.
