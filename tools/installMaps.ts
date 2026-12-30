// Invoked by setup.sh --prebuilt. The release tag and SHA-256 hashes come from
// the checkout so a partial download can never become a live map.
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { once } from "node:events";
import { createReadStream, createWriteStream, existsSync, mkdirSync, renameSync, rmSync } from "node:fs";
import { join } from "node:path";
import { pipeline } from "node:stream/promises";
import { createZstdDecompress } from "node:zlib";

const releases = "https://github.com/bddicken/papers/releases/download";
type Part = { file: string; bytes: number; sha256: string };
type MapFiles = { papers: number; parts: Part[] };
type Release = { tag: string; maps: Record<string, MapFiles> };

export async function download(tag: string, file: string, path: string) {
  const response = await fetch(`${releases}/${encodeURIComponent(tag)}/${encodeURIComponent(file)}`);
  if (!response.ok || !response.body) {
    await response.body?.cancel();
    throw new Error(`Could not download ${file} (HTTP ${response.status}). If the release is unavailable, run ./setup.sh --all to build from OpenAlex.`);
  }
  await pipeline(response.body, createWriteStream(path));
}

async function verified(path: string, part: Part) {
  const file = Bun.file(path);
  if (!(await file.exists()) || file.size !== part.bytes) return false;
  const digest = createHash("sha256");
  for await (const buf of createReadStream(path, { highWaterMark: 1024 * 1024 })) digest.update(buf);
  return digest.digest("hex") === part.sha256;
}

async function* joinedParts(files: string[]) {
  for (const file of files) yield* createReadStream(file, { highWaterMark: 1024 * 1024 });
}

export async function installMap(build: string, name: string, release: Release, fetchPart = download) {
  const map = release.maps[name];
  if (!Object.hasOwn(release.maps, name)) throw new Error(`Unknown map: ${name}`);
  const root = join(build, name);
  const live = join(root, "serve");
  if (existsSync(live) || existsSync(join(root, ".setup-in-progress"))) {
    throw new Error(`Existing build in ${root}. Move it aside before installing this map.`);
  }
  if (!Bun.which("tar")) throw new Error("Install tar to unpack the maps.");
  const cache = join(root, ".download-" + release.tag);
  mkdirSync(cache, { recursive: true });
  const paths = map.parts.map((part) => join(cache, part.file));
  console.log(`Installing ${name} from ${release.tag} (${map.papers.toLocaleString()} papers)`);
  // Keep successful parts across retries. Only one map's downloads are needed at a time.
  for (let i = 0; i < map.parts.length; i += 3) {
    await Promise.all(map.parts.slice(i, i + 3).map(async (part, j) => {
      const path = paths[i + j];
      if (await verified(path, part)) {
        console.log(`Reusing ${part.file}`);
        return;
      }
      console.log(`Downloading ${part.file} (${Math.ceil(part.bytes / 1e6)} MB)`);
      await fetchPart(release.tag, part.file, path);
      if (!(await verified(path, part))) throw new Error(`Checksum failed for ${part.file}.`);
    }));
  }

  console.log(`Unpacking ${name}…`);
  // Stream through Bun's decoder and tar without a second copy of the archive.
  const tar = spawn("tar", ["-xf", "-", "--no-same-owner", "-C", cache], { stdio: ["pipe", "inherit", "inherit"] });
  const [[code]] = await Promise.all([
    once(tar, "close"),
    pipeline(joinedParts(paths), createZstdDecompress({ chunkSize: 1024 * 1024 }), tar.stdin),
  ]);
  if (code !== 0) throw new Error(`Failed to extract ${name}.`);
  const unpacked = join(cache, "serve");
  const meta = await Bun.file(join(unpacked, "meta.json")).json();
  if (meta.name !== name || meta.papers !== map.papers || !Bun.file(join(unpacked, "links.sqlite")).size) {
    throw new Error(`Unexpected map contents for ${name}.`);
  }
  renameSync(unpacked, live);
  rmSync(cache, { recursive: true });
  console.log(`Installed ${name}.`);
}

if (import.meta.main) {
  try {
    const release: Release = await Bun.file(join(import.meta.dir, "maps.json")).json();
    const build = join(import.meta.dir, "..", "data", "build");
    for (const name of Bun.argv.slice(2)) await installMap(build, name, release);
  } catch (err) {
    console.error(err instanceof Error ? err.message : err);
    console.error("Rerun the setup command to resume. Completed downloads will be checked and reused.");
    process.exitCode = 1;
  }
}
