import { afterEach, expect, spyOn, test } from "bun:test";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { download, installMap } from "./installMaps";

const roots: string[] = [];
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true });
});

function releaseFixture() {
  const dir = mkdtempSync(join(tmpdir(), "papers test "));
  roots.push(dir);
  mkdirSync(join(dir, "serve"));
  writeFileSync(join(dir, "serve", "meta.json"), JSON.stringify({ name: "cs", papers: 123 }));
  writeFileSync(join(dir, "serve", "links.sqlite"), "reading links");
  const tar = Bun.spawnSync(["tar", "-cf", "-", "serve"], { cwd: dir });
  expect(tar.exitCode).toBe(0);
  const archive = Bun.zstdCompressSync(tar.stdout);
  const split = Math.floor(archive.length / 2);
  const files = new Map([["part-000", archive.slice(0, split)], ["part-001", archive.slice(split)]]);
  const parts = [...files].map(([file, bytes]) => ({
    file, bytes: bytes.length, sha256: createHash("sha256").update(bytes).digest("hex"),
  }));
  const release = { tag: "maps-test", maps: { cs: { papers: 123, parts } } };
  const build = join(dir, "data", "build");
  const live = join(build, "cs", "serve");
  const calls: string[] = [];
  const get = async (tag: string, file: string, path: string) => {
    expect(tag).toBe(release.tag);
    calls.push(file);
    writeFileSync(path, files.get(file)!);
  };
  return { build, live, release, calls, get };
}

test("download directly from the public release and reject HTTP errors", async () => {
  const { build } = releaseFixture();
  mkdirSync(build, { recursive: true });
  const path = join(build, "chunk");
  const request = spyOn(globalThis, "fetch").mockResolvedValue(new Response("data"));
  try {
    await download("maps-test", "cs.part-000", path);
    expect(request).toHaveBeenCalledWith("https://github.com/bddicken/papers/releases/download/maps-test/cs.part-000");
    expect(await Bun.file(path).text()).toBe("data");
    request.mockResolvedValue(new Response("missing", { status: 404 }));
    await expect(download("maps-test", "cs.part-000", path)).rejects.toThrow("HTTP 404");
    expect(await Bun.file(path).text()).toBe("data");
  } finally {
    request.mockRestore();
  }
});

test("reject a damaged part, resume from verified parts, and never overwrite a live map", async () => {
  const { build, live, release, calls, get } = releaseFixture();
  await expect(installMap(build, "cs", release, async (tag, file, path) => {
    await get(tag, file, path);
    if (file === "part-001") writeFileSync(path, new Uint8Array(release.maps.cs.parts[1].bytes));
  })).rejects.toThrow("Checksum failed");
  expect(existsSync(live)).toBe(false);
  calls.length = 0;
  await installMap(build, "cs", release, get);
  expect(calls).toEqual(["part-001"]);
  expect(await Bun.file(join(live, "links.sqlite")).text()).toBe("reading links");
  expect(readdirSync(join(build, "cs"))).toEqual(["serve"]);
  await expect(installMap(build, "cs", release, get)).rejects.toThrow("Existing build");
  expect(calls).toHaveLength(1);
});

test("do not install the wrong map, even if its parts are intact", async () => {
  const { build, live, release, get } = releaseFixture();
  release.maps.cs.papers++;
  await expect(installMap(build, "cs", release, get)).rejects.toThrow("Unexpected map");
  expect(existsSync(live)).toBe(false);
  await expect(installMap(build, "../cs", release, get)).rejects.toThrow("Unknown map");
});
