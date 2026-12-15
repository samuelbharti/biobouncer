// pull() and the snapshot builders (F8). The parser inputs are the ones the
// Python tests use, so the three packages build the same snapshot from the same
// text. The download goes through a stubbed fetch; nothing touches the network.

import { existsSync, mkdtempSync, readdirSync, readFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { checkId } from "../src/core";
import { NoBuilderError, RemoteError } from "../src/errors";
import { cacheBaseDir } from "../src/io";
import { parseHgncTsv, parseObo, pull } from "../src/pull";
import { getSource } from "../src/registry";

const realFetch = globalThis.fetch;
let cache = "";
beforeEach(() => {
  cache = mkdtempSync(join(tmpdir(), "biobouncer-pull-"));
  process.env.BIOBOUNCER_CACHE_DIR = cache;
});
afterEach(() => {
  globalThis.fetch = realFetch;
  vi.restoreAllMocks();
});

function serve(text: string, status = 200): string[] {
  const urls: string[] = [];
  globalThis.fetch = (async (url: string | URL) => {
    urls.push(String(url));
    return new Response(text, { status });
  }) as typeof fetch;
  return urls;
}

const pattern = (source: string) => getSource(source).pattern;

const OBO_PARITY = [
  "format-version: 1.2",
  "data-version: releases/2026-01-01",
  "",
  "[Term]",
  "id: GO:0006915",
  "name: apoptotic process",
  "",
  "[Term]",
  "id: GO:0006917",
  "name: obsolete induction of apoptosis",
  "is_obsolete: true",
  "replaced_by: GO:0006915",
  "",
  "[Term]",
  "id: GO:0008150",
  "name: biological_process",
  "alt_id: GO:0000004",
  "",
  "[Term]",
  "id: GO:0000005",
  "name: obsolete term with no replacement",
  "is_obsolete: true",
  "consider: GO:0008150",
  "",
  "[Typedef]",
  "id: part_of",
  "name: part of",
].join("\n");

describe("parseObo", () => {
  it("reads the version and keeps only ids that match", () => {
    const text = [
      "format-version: 1.2",
      "data-version: releases/2026-07-06",
      "",
      "[Term]",
      "id: MONDO:0005148",
      "name: type 2 diabetes mellitus",
      "",
      "[Term]",
      "id: MONDO:0007739",
      "",
      "[Typedef]",
      "id: RO:0002211",
    ].join("\n");
    const built = parseObo(text, pattern("mondo"));
    expect(built.version).toBe("2026-07-06");
    expect(built.ids).toEqual(["MONDO:0005148", "MONDO:0007739"]);
    expect(built.retired.size).toBe(0);
  });

  it("drops obsolete terms and maps them to their successors", () => {
    const built = parseObo(OBO_PARITY, pattern("go"));
    expect(built.version).toBe("2026-01-01");
    expect(built.ids).toEqual(["GO:0006915", "GO:0008150"]);
    expect(Object.fromEntries(built.retired)).toEqual({
      "GO:0000004": "GO:0008150",
      "GO:0000005": "",
      "GO:0006917": "GO:0006915",
    });
  });

  it("strips a trailing comment from a value", () => {
    const text = [
      "[Term]",
      "id: GO:0006917",
      "is_obsolete: true",
      "replaced_by: GO:0006915 ! apoptotic process",
      "[Term]",
      "id: GO:0006915 ! apoptotic process",
    ].join("\n");
    const built = parseObo(text, pattern("go"));
    expect(built.ids).toEqual(["GO:0006915"]);
    expect(Object.fromEntries(built.retired)).toEqual({ "GO:0006917": "GO:0006915" });
  });

  it("sends the alt_id of an obsolete term to its first successor", () => {
    const text = [
      "[Term]",
      "id: GO:0000010",
      "is_obsolete: true",
      "alt_id: GO:0000011",
      "replaced_by: GO:0000020",
      "replaced_by: GO:0000030",
      "[Term]",
      "id: GO:0000012",
      "is_obsolete: true",
      "alt_id: GO:0000013",
      "[Term]",
      "id: GO:0000020",
    ].join("\n");
    const built = parseObo(text, pattern("go"));
    expect(built.ids).toEqual(["GO:0000020"]);
    expect(Object.fromEntries(built.retired)).toEqual({
      "GO:0000010": "GO:0000020",
      "GO:0000011": "GO:0000020",
      "GO:0000012": "",
    });
  });
});

describe("parseHgncTsv", () => {
  it("reads approved symbols, retired symbols, and aliases", () => {
    const text = [
      ["symbol", "status", "prev_symbol", "alias_symbol"].join("\t"),
      "TP53\tApproved\t\tP53",
      "KMT2A\tApproved\tMLL\tMLL1|ALL-1",
      "KMT2D\tApproved\tMLL2|MLL4\t",
      "EGFR\tEntry Withdrawn\t\t",
      "CARS1\tApproved\tCARS\t",
      "FOO\tApproved\tSHARED\t",
      "BAR\tApproved\tSHARED\t",
      "BAZ\tApproved\tTP53\t",
      "GENEA\tApproved\tOLD1\t",
      "GENEB\tApproved\t\tOLD1",
    ].join("\n");
    const built = parseHgncTsv(text, pattern("hgnc"));
    expect(built.version).toBeNull();
    expect(built.ids).toEqual([
      "BAR",
      "BAZ",
      "CARS1",
      "FOO",
      "GENEA",
      "GENEB",
      "KMT2A",
      "KMT2D",
      "TP53",
    ]);
    expect(Object.fromEntries(built.retired)).toEqual({
      "ALL-1": "KMT2A",
      CARS: "CARS1",
      MLL: "KMT2A",
      MLL1: "KMT2A",
      MLL2: "KMT2D",
      MLL4: "KMT2D",
      OLD1: "GENEA",
      P53: "TP53",
    });
    expect(built.aliases).toEqual(["ALL-1", "MLL1", "P53"]);
  });
});

describe("pull", () => {
  it("writes an OBO snapshot and its retired map, which cache mode reads", async () => {
    const urls = serve(OBO_PARITY);
    const dest = await pull("go", { quiet: true });
    expect(urls).toEqual([String(getSource("go").cache?.obo_url)]);
    expect(dest).toBe(join(cache, "go", "2026-01-01.txt"));
    expect(readFileSync(dest, "utf8")).toBe("GO:0006915\nGO:0008150\n");
    expect(readFileSync(join(cache, "go", "2026-01-01.retired.tsv"), "utf8")).toBe(
      "GO:0000004\tGO:0008150\nGO:0000005\t\nGO:0006917\tGO:0006915\n",
    );
    const res = checkId(
      ["GO:0006917", "GO:0000005", "GO:0000004", "GO:0008150"],
      "go",
      {
        how: "cache",
        version: "2026-01-01",
      },
    );
    expect(res.map((r) => [r.valid, r.suggestion])).toEqual([
      [false, "GO:0006915"],
      [false, null],
      [false, "GO:0008150"],
      [true, null],
    ]);
  });

  it("marks each HGNC alias in the retired map", async () => {
    serve(
      [
        ["symbol", "status", "prev_symbol", "alias_symbol"].join("\t"),
        "KMT2A\tApproved\tMLL\tHRX",
      ].join("\n"),
    );
    await pull("hgnc", { version: "t1", quiet: true });
    expect(readFileSync(join(cache, "hgnc", "t1.retired.tsv"), "utf8")).toBe(
      "HRX\tKMT2A\talias\nMLL\tKMT2A\n",
    );
    const res = checkId(["HRX", "MLL"], "hgnc", { how: "cache", version: "t1" });
    expect(res.map((r) => [r.suggestion, r.suggestionKind])).toEqual([
      ["KMT2A", "alias"],
      ["KMT2A", "replaced"],
    ]);
  });

  it("fills the pinned HGNC date into the download address", async () => {
    const urls = serve("symbol\tstatus\nTP53\tApproved\n");
    await pull("hgnc", { quiet: true });
    const pinned = String(getSource("hgnc").default_version);
    expect(urls[0]).toContain(pinned);
    expect(existsSync(join(cache, "hgnc", `${pinned}.txt`))).toBe(true);
  });

  it("prints where it downloads from and what it wrote", async () => {
    serve(OBO_PARITY);
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    const dest = await pull("go");
    expect(log.mock.calls.map((c) => c[0])).toEqual([
      `Downloading ${String(getSource("go").cache?.obo_url)} ...`,
      `Wrote 2 ids to ${dest}`,
    ]);
  });

  it("throws NoBuilderError for a source with no builder", async () => {
    await expect(pull("ensembl")).rejects.toThrow(
      new NoBuilderError("No snapshot builder is available for 'ensembl'."),
    );
  });

  it.each(["<html><body>Service down</body></html>", ""])(
    "writes nothing when the download holds no identifiers (%j)",
    async (payload) => {
      serve(payload);
      await expect(
        pull("mondo", { version: "2026-01-01", quiet: true }),
      ).rejects.toThrow(/held no identifiers/);
      expect(readdirSync(cache)).toEqual([]);
    },
  );

  it("throws RemoteError for a failed download", async () => {
    serve("", 503);
    await expect(pull("mondo", { quiet: true })).rejects.toBeInstanceOf(RemoteError);
    expect(readdirSync(cache)).toEqual([]);
  });
});

describe("cacheBaseDir", () => {
  const saved = { ...process.env };
  afterEach(() => {
    process.env = { ...saved };
  });

  it("matches the folder Python uses on this platform", () => {
    delete process.env.BIOBOUNCER_CACHE_DIR;
    const home = homedir();
    if (process.platform === "win32") {
      process.env.LOCALAPPDATA = join(home, "AppData", "Local");
      expect(cacheBaseDir()).toBe(
        join(home, "AppData", "Local", "biobouncer", "biobouncer", "Cache"),
      );
    } else if (process.platform === "darwin") {
      expect(cacheBaseDir()).toBe(join(home, "Library", "Caches", "biobouncer"));
    } else {
      process.env.XDG_CACHE_HOME = "/tmp/xdg";
      expect(cacheBaseDir()).toBe(join("/tmp/xdg", "biobouncer"));
      process.env.XDG_CACHE_HOME = "";
      expect(cacheBaseDir()).toBe(join(home, ".cache", "biobouncer"));
    }
  });
});
