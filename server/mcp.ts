// Local, read-only MCP over newline-delimited JSON-RPC. Stdout is protocol only.
import { join } from "node:path";
import { paperLinks } from "../web/src/paperLinks";
import { createCorpusStore, LISTS, SAMPLE_CAPS, type Corpus, type CorpusStore, type PaperBrief } from "./corpus";

const annotations = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false };
const text = { type: "string", minLength: 1 };
const integer = { type: "integer" };
const pid = { ...integer, minimum: 0, description: "Zero-based paper ID within the selected map." };
const map = { ...text, description: "Installed map name. Defaults to the server's preferred map." };
const limit = (value: number, maximum: number, minimum = 1) => ({ ...integer, minimum, maximum, default: value });
const pids = (maxItems: number) => ({ type: "array", items: pid, minItems: 1, maxItems });

type Field = {
  default?: number | boolean;
  type: string | string[];
  enum?: string[];
  minimum?: number;
  maximum?: number;
  maxItems?: number;
};

function tool(name: string, description: string, fields: Record<string, Field>, required: string[] = []) {
  const properties: Record<string, Field> = { map, ...fields };
  return { name, description, annotations, inputSchema: { type: "object", properties, required, additionalProperties: false } };
}

const tools = [
  tool("list_maps", "List installed maps and the groups, areas and date range of the requested or default map.", {}),
  tool("search_papers", "Search titles and authors, or look up a DOI or OpenAlex work ID (W123). Returns map-local PIDs.", {
    query: text, limit: limit(10, 50),
  }, ["query"]),
  tool("get_paper", "Read metadata, validated reading links, citation history and top neighbours. Provide one of pid, doi, or openalex_id.", {
    pid, doi: text, openalex_id: text, refs_limit: limit(15, 50, 0), cited_limit: limit(15, 50, 0),
    include_history: { type: "boolean", default: true },
  }),
  tool("get_citations", "Page through a paper's references (refs) or papers citing it (cited), most cited first.", {
    pid, direction: { type: "string", enum: ["refs", "cited"] }, offset: { ...integer, minimum: 0 }, limit: limit(25, 100),
  }, ["pid", "direction"]),
  tool("get_lineage", "Trace influential predecessors and successors through time. Edges run from citing to cited PID.", {
    pid, back_depth: limit(4, 5, 0), forward_depth: limit(3, 4, 0),
  }, ["pid"]),
  tool("discover_papers", "Browse curated lists, optionally filtered by group ID, key or name and inclusive publication years. " +
    Object.entries(LISTS).map(([k, v]) => `${k}: ${v.blurb}`).join(" "), {
    kind: { type: "string", enum: Object.keys(LISTS) }, group: { type: ["integer", "string"] },
    from_year: integer, to_year: integer, limit: limit(20, 100),
  }),
  tool("related_papers", "Rank non-seed papers by sampled co-citations (cited together) and coupling (shared references).", {
    pids: pids(10), mode: { type: "string", enum: ["both", "cocitation", "coupling"] }, limit: limit(15, 50),
  }, ["pids"]),
  tool("citation_history", "Get sparse yearly citation counts for up to 50 papers. Missing years have zero citations.", {
    pids: pids(50),
  }, ["pids"]),
];

class InvalidParams extends Error {}
class ToolError extends Error {}
const object = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);
const whole = (x: unknown): x is number => typeof x === "number" && Number.isSafeInteger(x);

function validate({ name, inputSchema: schema }: typeof tools[number], args: Record<string, unknown>) {
  for (const key of schema.required) if (!Object.hasOwn(args, key)) throw new InvalidParams(`Missing ${key}`);
  if (name === "get_paper" && !["pid", "doi", "openalex_id"].some((key) => Object.hasOwn(args, key))) {
    throw new InvalidParams("Provide one of pid, doi, or openalex_id.");
  }
  for (const [key, value] of Object.entries(args)) {
    if (!Object.hasOwn(schema.properties, key)) throw new InvalidParams(`Unknown argument: ${key}`);
    const field = schema.properties[key];
    const types = Array.isArray(field.type) ? field.type : [field.type];
    const valid = types.some((type) => {
      if (type === "integer") return whole(value);
      if (type === "string") return typeof value === "string" && (field.enum !== undefined || value.trim().length > 0);
      if (type === "array") return Array.isArray(value) && value.every(whole);
      return type === typeof value;
    });
    if (!valid) throw new InvalidParams(`Invalid ${key}`);
    if (field.enum && !field.enum.includes(String(value))) {
      throw new ToolError(`Invalid ${key}: ${value}. Allowed: ${field.enum.join(", ")}.`);
    }
    if (Array.isArray(value) && field.maxItems && (value.length < 1 || value.length > field.maxItems)) {
      throw new ToolError(`${key} must contain 1..${field.maxItems} PIDs.`);
    }
    if (whole(value) && key !== "pid" && field.minimum !== undefined &&
        (value < field.minimum || value > (field.maximum ?? Infinity))) {
      const range = field.maximum === undefined ? `at least ${field.minimum}` : `${field.minimum}..${field.maximum}`;
      throw new ToolError(`${key} must be ${range}.`);
    }
  }
}

function compact(c: Corpus, p: PaperBrief) {
  const area = c.meta.areas.find((a) => a.id === p.area);
  const group = c.meta.groups.find((g) => g.id === area?.group);
  return {
    pid: p.pid, title: p.title, byline: p.byline, year: p.year, venue: p.venue, cites: p.cites,
    area: p.area, area_name: area?.name ?? null, group: area?.group ?? null, group_name: group?.name ?? null,
    half_life_years: p.half === 255 ? null : p.half, recent_share: Number((p.recent / 255).toFixed(3)),
  };
}

function history(c: Corpus, pid: number) {
  const { year, n } = c.sparseHist(pid);
  return { year, count: n };
}

async function invoke(store: CorpusStore, name: string, args: Record<string, unknown>) {
  const spec = tools.find((t) => t.name === name);
  if (!spec) throw new InvalidParams(`Unknown tool: ${name}`);
  validate(spec, args);
  const map = typeof args.map === "string" ? args.map : undefined;
  if (name === "list_maps" || !store.defaultMapName()) store.scan();
  const preferred = store.defaultMapName();
  if (!preferred) {
    const hint = `No maps found under ${store.buildDir}. Run ./setup.sh --prebuilt cs to install computer science.`;
    if (name === "list_maps") return { default: null, maps: [], hint };
    throw new ToolError(hint);
  }
  const unknownMap = () => new ToolError(`Unknown map: ${map}. Installed maps: ${store.listMaps().map((m) => m.name).join(", ")}.`);
  if (name === "list_maps") {
    const maps = store.listMaps();
    const selected = map ?? preferred;
    if (!maps.some((m) => m.name === selected)) throw unknownMap();
    try {
      const { label, papers, edges, citations, y0, lastYear, source, groups, areas } = store.readMeta(selected);
      const details = { name: selected, label, papers, edges, citations, y0, lastYear, source, groups, areas };
      return { default: preferred, maps, details };
    } catch {
      return { default: preferred, maps, details: null, details_error: `Unable to read meta.json for ${selected}.` };
    }
  }
  const c = await store.get(map);
  if (!c) throw unknownMap();
  const { y0, lastYear, groups } = c.meta;
  const brief = (p: PaperBrief) => compact(c, p);
  const num = (key: string, fallback: number) => whole(args[key]) ? args[key] : fallback;
  const check = (pid: number) => {
    if (pid < 0 || pid >= c.N) throw new ToolError(`Invalid PID: ${pid} in ${c.name}. Allowed: 0..${c.N - 1}.`);
    return pid;
  };
  const pid = whole(args.pid) ? check(args.pid) : null;
  const seeds = Array.isArray(args.pids) ? args.pids.map(check) : [];
  switch (name) {
    case "search_papers": {
      const limit = num("limit", 10);
      return { map: c.name, results: c.search(String(args.query), limit).slice(0, limit).map(brief) };
    }
    case "get_paper": {
      let id = pid;
      if (id === null && typeof args.doi === "string") id = c.lookupByDoi(args.doi);
      if (id === null && typeof args.openalex_id === "string") {
        const match = /^(?:https?:\/\/openalex\.org\/)?W?(\d+)$/i.exec(args.openalex_id.trim());
        if (match && Number.isSafeInteger(Number(match[1]))) id = c.lookupByOpenAlex(Number(match[1]));
      }
      const p = id === null ? null : c.detail(id);
      if (!p) throw new ToolError(`Paper not found in ${c.name}`);
      const links = paperLinks(p);
      const href = (label: string) => links.find((l) => l.label === label)?.href ?? null;
      const page = (kind: "refs" | "cited") => {
        const { total, items } = c.neighbors(p.pid, kind, 0, num(`${kind}_limit`, 15));
        return { total, items: items.map(brief) };
      };
      return {
        map: c.name, ...brief(c.briefs([p.pid])[0]), oa: p.oa, openalex_id: `W${p.oa}`, doi: p.doi, authors: p.authors, n_authors: p.n_authors,
        date: p.date, type: p.type, topic: p.topic, topic_name: p.topic_name, n_refs: p.n_refs, fwci: p.fwci,
        year_listed: p.year_listed, adopted: p.adopted, peak: p.peak,
        links: {
          open_access_url: href("Read paper"), source_url: href("Source page"),
          doi_url: links.find((l) => l.href.startsWith("https://doi.org/"))?.href ?? null,
          scholar_url: href("Scholar") ?? href("Find on Scholar"), openalex_url: href("OpenAlex"), items: links,
        },
        history: args.include_history === false ? undefined : history(c, p.pid), refs: page("refs"), cited: page("cited"),
      };
    }
    case "get_citations": {
      const page = c.neighbors(pid!, args.direction === "refs" ? "refs" : "cited", num("offset", 0), num("limit", 25));
      return { map: c.name, ...page, items: page.items.map(brief) };
    }
    case "get_lineage": {
      const tree = c.lineage(pid!, null, num("back_depth", 4), num("forward_depth", 3));
      return { map: c.name, root: pid, papers: [brief(c.briefs([pid!])[0]), ...tree.items.map(brief)], edges: tree.edges.map(([citing, cited]) => ({ citing, cited })) };
    }
    case "discover_papers": {
      const kind = String(args.kind ?? "top");
      const key = String(args.group).trim().toLowerCase();
      const group = args.group === undefined ? undefined : groups.find((g) =>
        String(g.id) === key || g.key.toLowerCase() === key || g.name.toLowerCase() === key);
      if (args.group !== undefined && !group) {
        const choices = groups.map((g) => `${g.id}: ${g.key} (${g.name})`).join(", ");
        throw new ToolError(`Unknown group: ${args.group}. Allowed: ${choices}.`);
      }
      const from = num("from_year", y0);
      const to = num("to_year", lastYear);
      if (from > to) throw new ToolError("from_year must not exceed to_year.");
      return { map: c.name, kind, items: c.briefs(c.list(kind, group?.id ?? null, from, to, num("limit", 20))).map(brief) };
    }
    case "related_papers": {
      const mode = args.mode === "cocitation" || args.mode === "coupling" ? args.mode : "both";
      const items = c.related(seeds, { mode, limit: num("limit", 15) });
      return {
        map: c.name, mode, sampled: true, sample_caps: SAMPLE_CAPS,
        items: items.map((p) => ({
          ...brief(p), co_citations: p.co_citations, shared_refs: p.shared_refs, matched_seeds: p.matched_seeds, score: p.score,
        })),
      };
    }
    case "citation_history":
      return { map: c.name, items: c.briefs(seeds).map(({ pid, title, year, cites }) => ({ pid, title, year, cites, history: history(c, pid) })) };
    default:
      throw new InvalidParams(`Unknown tool: ${name}`);
  }
}

function error(id: string | number | null, code: number, message: string) {
  return { jsonrpc: "2.0", id, error: { code, message } };
}

export function createMcpHandler(store: CorpusStore) {
  async function single(request: unknown) {
    if (!object(request)) return error(null, -32600, "Invalid Request");
    const { id, method, params = {} } = request;
    const validId = typeof id === "string" || (typeof id === "number" && Number.isFinite(id));
    if (request.jsonrpc !== "2.0" || typeof method !== "string" || (id !== undefined && !validId)) {
      return error(validId ? id : null, -32600, "Invalid Request");
    }
    if (id === undefined) return null;
    const ok = (result: unknown) => ({ jsonrpc: "2.0", id, result });
    if (!object(params)) return error(id, -32602, "Invalid params");
    switch (method) {
      case "initialize": {
        const { protocolVersion: version = "2025-03-26" } = params;
        if (typeof version !== "string") return error(id, -32602, "Invalid protocolVersion");
        return ok({
          protocolVersion: version === "2025-03-26" || version === "2024-11-05" ? version : "2025-06-18",
          capabilities: { tools: {} }, serverInfo: { name: "papers", version: "0.1.0" },
          instructions: "Use list_maps to choose a map, then search_papers or discover_papers. PIDs are local to each map.",
        });
      }
      case "ping": return ok({});
      case "tools/list": return ok({ tools });
      case "tools/call": {
        const { name, arguments: args = {} } = params;
        if (typeof name !== "string" || !name || !object(args)) return error(id, -32602, "Invalid tool call");
        try {
          const payload = await invoke(store, name, args);
          return ok({ content: [{ type: "text", text: JSON.stringify(payload) }] });
        } catch (err) {
          if (err instanceof InvalidParams) return error(id, -32602, err.message);
          if (!(err instanceof ToolError)) console.error(err);
          const text = err instanceof ToolError ? err.message : "This map is not available right now.";
          return ok({ isError: true, content: [{ type: "text", text }] });
        }
      }
      default: return error(id, -32601, "Method not found");
    }
  }
  return async (message: unknown) => {
    if (!Array.isArray(message)) return single(message);
    if (!message.length) return error(null, -32600, "Invalid Request");
    const responses = [];
    for (const item of message) {
      const reply = await single(item);
      if (reply !== null) responses.push(reply);
    }
    return responses.length ? responses : null;
  };
}

// Only LF delimits messages. Unicode line separators are legal inside JSON strings.
async function* inputLines() {
  const decoder = new TextDecoder();
  let pending = "";
  for await (const chunk of process.stdin) {
    pending += decoder.decode(chunk, { stream: true });
    const lines = pending.split("\n");
    pending = lines.pop()!;
    for (const line of lines) if (line.trim()) yield line.replace(/\r$/, "");
  }
  pending += decoder.decode();
  if (pending.trim()) yield pending.replace(/\r$/, "");
}

if (import.meta.main) {
  const store = createCorpusStore({
    buildDir: process.env.PAPERS_BUILD ?? join(import.meta.dir, "../data/build"),
    defaultMap: process.env.PAPERS_MAP, loadTiles: false, log: console.error,
  });
  const handle = createMcpHandler(store);
  let stopping = false;
  const stop = () => {
    stopping = true;
    process.stdin.destroy();
  };
  process.once("SIGINT", stop);
  process.once("SIGTERM", stop);
  try {
    for await (const line of inputLines()) {
      if (stopping) break;
      let request: unknown;
      try {
        request = JSON.parse(line);
      } catch {
        process.stdout.write(JSON.stringify(error(null, -32700, "Parse error")) + "\n");
        continue;
      }
      const response = await handle(request);
      if (response) process.stdout.write(JSON.stringify(response) + "\n");
    }
  } catch (err) {
    if (!stopping) throw err;
  } finally {
    await store.closeAll();
  }
}
