# Papers

Explore 13.6 million computer science papers and 115 million citation links from [OpenAlex](https://openalex.org/). Each stream follows a research area. Newer papers appear higher up, and larger dots have more citations.

![Tide view of computer science research, with colored streams and citation links between papers](docs/tide.png)

Search for a paper and click its dot to see what it cites and who cited it. Drag across empty space to zoom in. Press `0` to return to the full map.

## Run locally

Install [Bun](https://bun.sh/) and [build a map](docs/guide.md#rebuild-the-data) or copy an existing map into `data/build/<name>/serve/`. The generated datasets are excluded from Git.

```sh
./start.sh
```

Open [localhost:4600](http://localhost:4600). See the [project guide](docs/guide.md) for controls, development, and data sources.
