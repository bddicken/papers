"""Prepare checked maps for a private GitHub release. Never uploads anything."""
import argparse
import hashlib
import json
import subprocess
import tarfile
from pathlib import Path

BUILD = Path(__file__).resolve().parent.parent / "data" / "build"
PART_SIZE = 768 * 1024 * 1024
FILES = """meta.json bands.json papers.sqlite links.sqlite tileindex.bin
           x.f64 y.f64 cites.u32 year.u16 area.u8 lvl.u8 half.u8 recent.u8
           refs.idx refs.dat cites.idx cites.dat hist.idx hist.yr hist.n""".split()


def contents(serve, meta):
    # Only include the runtime files. No build databases, caches or machine metadata.
    for name in FILES:
        yield serve / name
    for lens in ("", "cites", "now", "life"):
        folder = serve
        if lens:
            folder = serve / "lens" / lens
            yield folder / "lvl.u8"
            yield folder / "tileindex.bin"
        tiles = sorted((folder / "tiles").glob("*/*.bin"))
        expected = (meta["lenses"][lens] if lens else meta)["tiles"]
        if len(tiles) != expected:
            raise ValueError(f"Expected {expected} tiles in {folder}, found {len(tiles)}")
        yield from tiles


def package(serve, dest):
    name = serve.parent.name
    meta = json.loads((serve / "meta.json").read_text())
    if meta["name"] != name:
        raise ValueError(f"Unexpected map in {serve}")
    print(f"Packing {name} ({meta['papers']:,} papers)", flush=True)
    archive = dest / f"{name}.tar.zst"
    with subprocess.Popen(["zstd", "-q", "-10", "-T4", "-o", archive], stdin=subprocess.PIPE) as proc:
        with proc.stdin, tarfile.open(fileobj=proc.stdin, mode="w|", bufsize=128 * 1024,
                                    copybufsize=128 * 1024, format=tarfile.GNU_FORMAT) as tar:
            for path in contents(serve, meta):
                if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(serve.resolve()):
                    raise ValueError(f"Missing file or unexpected link at {path}")
                info = tarfile.TarInfo(path.relative_to(serve.parent).as_posix())
                info.size = path.stat().st_size
                info.mtime = int(path.stat().st_mtime)
                with path.open("rb") as f:
                    tar.addfile(info, f)
        if proc.wait():
            raise RuntimeError(f"Compression failed for {name}")
    parts = []
    with archive.open("rb") as data:
        while data.tell() < archive.stat().st_size:
            part = dest / f"{archive.name}.part-{len(parts):03}"
            digest = hashlib.sha256()
            with part.open("xb") as f:
                while f.tell() < PART_SIZE:
                    block = data.read(min(1024 * 1024, PART_SIZE - f.tell()))
                    if not block:
                        break
                    f.write(block)
                    digest.update(block)
            parts.append({"file": part.name, "bytes": part.stat().st_size, "sha256": digest.hexdigest()})
    print(f"{name}: {archive.stat().st_size:,} bytes in {len(parts)} parts", flush=True)
    archive.unlink()
    return {"papers": meta["papers"], "parts": parts}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tag", help="release tag, e.g. maps-2026-10-14-v1")
    ap.add_argument("dest", type=Path, help="new directory for release assets")
    args = ap.parse_args()
    args.dest.mkdir(parents=True)
    maps = {name: package(BUILD / name / "serve", args.dest) for name in ("aero", "civil", "biomed", "ee", "cs")}
    manifest = {"tag": args.tag, "maps": maps}
    (args.dest / "maps.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
