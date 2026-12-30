# Papers

Explore 13.6 million computer science papers and 115 million citation links from [OpenAlex](https://openalex.org/). Each stream follows a research area. Newer papers appear higher up, and larger dots have more citations.

![Tide view of computer science research, with colored streams and citation links between papers](docs/tide.png)

Search for a paper and click its dot to see what it cites and who cited it. **Read paper** opens a free copy when one is known. Otherwise, follow the publication or source link, or look for a copy on Scholar. Drag across empty space to zoom in. Press `0` to return to the full map.

## Run locally

The maps are too large for Git. For the **[five finished maps](https://github.com/bddicken/papers/releases/tag/maps-2026-10-14-v1)**
with corrected paper records and reading links, install [Bun](https://bun.sh/)
and the [GitHub CLI](https://cli.github.com/) on macOS or Linux. Sign in with
`gh auth login` if needed. Use an account with read access to this repository.

```sh
./setup.sh --prebuilt
./start.sh
```

Open [localhost:4600](http://localhost:4600). On later visits, just run
`./start.sh`. The five maps are an **18.15 GB download**. Allow 40 GB free for
installation. For computer science alone, use `./setup.sh --prebuilt cs`
(8.52 GB download, 25 GB free). Rerun the same command to resume a download.

### Build from public OpenAlex

The [setup script](setup.sh) can also read the public
[OpenAlex file list](https://openalex.s3.amazonaws.com/data/parquet/works/manifest.json)
and download the columns needed to build the maps yourself. This takes several
hours and requires Python 3.9+ with `venv`. No GitHub login or API key is needed.

Use `./setup.sh` for computer science (allow about 100 GB free) or
`./setup.sh --all` for all five (130 GB), then run `./start.sh`. Counts and
reading links can differ from the corrected release. The [guide](docs/guide.md)
covers [individual maps](docs/guide.md#install-the-finished-maps),
[custom builds](docs/guide.md#rebuild-the-data) and
[reading links](docs/guide.md#add-reading-links-to-existing-maps).
