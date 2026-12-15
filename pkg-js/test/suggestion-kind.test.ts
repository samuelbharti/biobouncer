// Suggestion kinds (D1, F7): every suggestion says where it came from, repair()
// applies format, replaced, and alias suggestions and leaves a nearest guess
// alone unless asked, and the repairable count follows the same rule.

import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { checkId } from "../src/core";
import { report } from "../src/report";
import { isRepairable, payload, type Result, resultDict } from "../src/schema";
import { synthesize } from "../src/synthesize";

let cache = "";
beforeEach(() => {
  cache = mkdtempSync(join(tmpdir(), "biobouncer-kind-"));
  process.env.BIOBOUNCER_CACHE_DIR = cache;
});

function kinds(values: string[], source: string, version?: string) {
  return checkId(values, source, { how: "cache", version }).map((r) => [
    r.suggestion,
    r.suggestionKind,
  ]);
}

describe("cache-mode kinds", () => {
  it("names a previous symbol replaced and an alias alias", () => {
    expect(kinds(["MLL", "ERBB1", "CARS"], "hgnc", "sample")).toEqual([
      ["KMT2A", "replaced"],
      ["EGFR", "alias"],
      ["CARS1", "replaced"],
    ]);
  });

  it("names a case fix format and an edit-distance guess nearest", () => {
    // The pinned HGNC snapshot: P53 is a real HGNC alias of TP53.
    expect(kinds(["tp53", "P53", "BRAC2", "BRCA3", "CD3"], "hgnc")).toEqual([
      ["TP53", "format"],
      ["TP53", "alias"],
      ["PRAC2", "nearest"],
      ["BRCA1", "nearest"],
      ["C3", "nearest"],
    ]);
  });

  it("names a case-insensitive retired match alias only when every key is an alias", () => {
    mkdirSync(join(cache, "hgnc"), { recursive: true });
    writeFileSync(join(cache, "hgnc", "t1.txt"), "KMT2A\nEGFR\n");
    writeFileSync(
      join(cache, "hgnc", "t1.retired.tsv"),
      "Abc1\tKMT2A\talias\nABC1\tKMT2A\nXyz\tEGFR\talias\nXYZ\tEGFR\talias\n",
    );
    expect(kinds(["abc1", "xyz"], "hgnc", "t1")).toEqual([
      ["KMT2A", "replaced"],
      ["EGFR", "alias"],
    ]);
  });

  it("keeps the kind of the last step that is not format", () => {
    // A padding fix, then a retired-id lookup: the kind is replaced.
    expect(kinds(["go:6917", " GO:0006917 "], "go", "sample")).toEqual([
      ["GO:0006915", "replaced"],
      ["GO:0006915", "replaced"],
    ]);
  });

  it("gives no kind when there is no suggestion", () => {
    const [r] = checkId("MONDO:9999999", "mondo", { how: "cache", version: "sample" });
    expect(r?.suggestion).toBeNull();
    expect(r?.suggestionKind).toBeNull();
  });
});

describe("pattern-mode kinds", () => {
  it("makes only format suggestions", () => {
    const out = checkId(["mondo:5148", "MONDO_0005148", " MONDO:0005148"], "mondo");
    expect(out.map((r) => r.suggestionKind)).toEqual(["format", "format", "format"]);
  });
});

describe("repair()", () => {
  const column = ["TP53", "MLL", "P53", "tp53", "BRAC2", "notagene", null];

  it("applies format, replaced, and alias, and leaves a nearest guess alone", () => {
    const r = report(column, "hgnc", { how: "cache" });
    expect(r.repair()).toEqual([
      "TP53",
      "KMT2A",
      "TP53",
      "TP53",
      "BRAC2",
      "notagene",
      null,
    ]);
  });

  it("applies a nearest guess with fuzzy", () => {
    const r = report(column, "hgnc", { how: "cache" });
    expect(r.repair({ fuzzy: true })).toEqual([
      "TP53",
      "KMT2A",
      "TP53",
      "TP53",
      "PRAC2",
      "notagene",
      null,
    ]);
  });

  it("counts only the suggestions repair() applies by default", () => {
    const r = report(column, "hgnc", { how: "cache" });
    expect(r.summary).toEqual({
      total: 7,
      valid: 1,
      invalid: 5,
      repairable: 3,
      missing: 1,
      indeterminate: 0,
    });
    expect(String(r)).toBe(
      "<biobouncer report on 'hgnc' (cache mode): 1 valid, 3 repairable, 2 invalid, 1 missing of 7>",
    );
  });

  it("shows the kind in each row", () => {
    const rows = report(["MLL", "BRAC2"], "hgnc", { how: "cache" }).toRows();
    expect(rows.map((row) => row.suggestionKind)).toEqual(["replaced", "nearest"]);
    expect(Object.keys(rows[0] ?? {})).toEqual([
      "input",
      "valid",
      "normalized",
      "suggestion",
      "suggestionKind",
      "reason",
      "error",
    ]);
  });
});

describe("isRepairable", () => {
  const base: Result = {
    input: "BRAC2",
    valid: false,
    normalized: null,
    suggestion: "PRAC2",
    suggestionKind: "nearest",
    reason: "not_found",
    sourceDb: "hgnc",
    version: null,
    species: null,
    how: "cache",
    error: null,
  };

  it("needs fuzzy for a nearest suggestion only", () => {
    expect(isRepairable(base)).toBe(false);
    expect(isRepairable(base, true)).toBe(true);
    expect(isRepairable({ ...base, suggestionKind: "alias" })).toBe(true);
    expect(
      isRepairable({ ...base, suggestion: null, suggestionKind: null }, true),
    ).toBe(false);
    expect(isRepairable({ ...base, valid: true }, true)).toBe(false);
  });
});

describe("the wire form", () => {
  it("writes suggestion_kind after suggestion, with schema version 3", () => {
    const p = payload(checkId(["MLL"], "hgnc", { how: "cache", version: "sample" }));
    expect(p.schema_version).toBe("3");
    const d = p.results[0];
    expect(d?.suggestion_kind).toBe("replaced");
    const keys = Object.keys(resultDict(checkId("x", "hgnc")[0] as Result));
    expect(keys.indexOf("suggestion_kind")).toBe(keys.indexOf("suggestion") + 1);
  });
});

describe("synthesize()", () => {
  it("carries the kind and sorts a nearest-only value as invalid", () => {
    const rows = synthesize("hgnc", { how: "cache", version: "sample" });
    for (const row of rows) {
      expect(row.suggestionKind === null).toBe(row.suggestion === null);
      if (row.category === "repairable") expect(row.suggestionKind).not.toBe("nearest");
    }
  });
});
