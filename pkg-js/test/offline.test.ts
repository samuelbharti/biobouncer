// Offline checks: input coercion, the snake_case wire form, cache-mode
// suggestions, natural version order, builderless sources, snapshots(), code-point
// fuzzy matching, synthesize() arguments, and snapshot reuse across calls.

import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { compareVersions, snapshotSet, snapshots } from "../src/cache";
import { checkId, isValidId } from "../src/core";
import {
  InvalidModeError,
  MissingSnapshotError,
  MissingVersionError,
  NoResolverError,
} from "../src/errors";
import { boundedLevenshtein, codePoints, fuzzyIndex, fuzzySuggest } from "../src/fuzzy";
import { payload, RESULT_FIELDS, type Result, resultDict } from "../src/schema";
import { synthesize } from "../src/synthesize";

let cache = "";
beforeEach(() => {
  cache = mkdtempSync(join(tmpdir(), "biobouncer-offline-"));
  process.env.BIOBOUNCER_CACHE_DIR = cache;
});

function snapshot(source: string, version: string, ids: string[], retired = ""): void {
  mkdirSync(join(cache, source), { recursive: true });
  writeFileSync(join(cache, source, `${version}.txt`), `${ids.join("\n")}\n`);
  if (retired) writeFileSync(join(cache, source, `${version}.retired.tsv`), retired);
}

describe("input values", () => {
  it("rejects values that are not strings or finite numbers", () => {
    for (const bad of [
      { a: 1 },
      true,
      Symbol("x"),
      () => 1,
      Number.POSITIVE_INFINITY,
    ]) {
      expect(() => checkId(bad as never, "hgnc")).toThrow(TypeError);
      expect(() => checkId(["TP53", bad] as never, "hgnc")).toThrow(TypeError);
    }
    expect(() => checkId(["TP53", ["BRCA1"]] as never, "hgnc")).toThrow(TypeError);
  });

  it("rejects iterables that are not arrays", () => {
    function* gen() {
      yield "TP53";
    }
    for (const bad of [new Set(["TP53"]), new Map([["TP53", 1]]), gen()]) {
      expect(() => checkId(bad as never, "hgnc")).toThrow(TypeError);
    }
    expect(() => checkId(new Uint8Array([1, 2]) as never, "hgnc")).toThrow(TypeError);
  });

  it("checks a String object as one value", () => {
    const boxed = new String("TP53") as never;
    expect(checkId(boxed, "hgnc")).toHaveLength(1);
    expect(isValidId(boxed, "hgnc")).toBe(true);
  });

  it("checks a finite number as the decimal string Python gives", () => {
    const inputs = checkId([97490, 1e21, 1.5, 1e-5, -0, 10n], "pdb").map(
      (r) => r.input,
    );
    expect(inputs).toEqual([
      "97490",
      "1000000000000000000000",
      "1.5",
      "1e-05",
      "0",
      "10",
    ]);
  });

  it("keeps the input length, with NaN and holes as missing", () => {
    const sparse = ["TP53", Number.NaN, null, undefined];
    sparse.length = 6;
    const out = isValidId(sparse, "hgnc");
    expect(out).toEqual([true, null, null, null, null, null]);
  });
});

describe("serialized output", () => {
  const r: Result = {
    input: "mondo:5148",
    valid: false,
    normalized: null,
    suggestion: "MONDO:0005148",
    suggestionKind: "format",
    reason: "malformed",
    sourceDb: "mondo",
    version: null,
    species: null,
    how: "pattern",
    error: null,
  };

  it("resultDict uses the schema keys in schema order", () => {
    const d = resultDict(r);
    expect(Object.keys(d)).toEqual([...RESULT_FIELDS]);
    expect(d.source_db).toBe("mondo");
    expect(JSON.stringify(d)).toBe(
      '{"input":"mondo:5148","valid":false,"normalized":null,"suggestion":"MONDO:0005148","suggestion_kind":"format","reason":"malformed","source_db":"mondo","version":null,"species":null,"how":"pattern","error":null}',
    );
  });

  it("payload wraps the results in the versioned envelope", () => {
    const p = payload(checkId(["MONDO:0005148", "mondo:5148", null], "mondo"));
    expect(Object.keys(p)).toEqual(["schema_version", "summary", "results"]);
    expect(p.summary).toEqual({
      total: 3,
      valid: 1,
      invalid: 1,
      repairable: 1,
      missing: 1,
      indeterminate: 0,
    });
    expect(Object.keys(p.summary)).toEqual([
      "total",
      "valid",
      "invalid",
      "repairable",
      "missing",
      "indeterminate",
    ]);
    expect(p.results[1]).toEqual(resultDict(r));
  });
});

describe("cache-mode suggestions", () => {
  it("stops at a retired id with no successor, before fuzzy matching", () => {
    snapshot("hgnc", "t1", ["TP53", "CD53"], "TP5\t\n");
    const [r] = checkId("TP5", "hgnc", { how: "cache", version: "t1" });
    expect(r?.valid).toBe(false);
    expect(r?.suggestion).toBeNull();
    // A retired id is not current even when it has no successor.
    expect(r?.reason).toBe("not_current");
  });

  it("matches retired keys without case only when they agree", () => {
    snapshot(
      "hgnc",
      "t2",
      ["KMT2A", "KMT2D", "ZZZ9"],
      "MLL\tKMT2A\nAbc1\tKMT2A\nABC1\tKMT2D\n",
    );
    const out = checkId(["mll", "abc1"], "hgnc", { how: "cache", version: "t2" });
    expect(out[0]?.suggestion).toBe("KMT2A");
    expect(out[0]?.reason).toBe("not_current");
    // abc1 matches two retired keys with different successors, so fuzzy decides.
    expect(out[1]?.suggestion).toBeNull();
  });

  it("does not match retired keys without case for a case-sensitive source", () => {
    const [r] = checkId("go:0006917", "go", { how: "cache", version: "sample" });
    expect(r?.suggestion).toBe("GO:0006915");
    snapshot("go", "t3", ["GO:0006915"], "GO:ABC\tGO:0006915\n");
    const [s] = checkId("GO:abc", "go", { how: "cache", version: "t3" });
    expect(s?.suggestion).toBeNull();
  });
});

describe("default snapshot version", () => {
  it("orders versions naturally", () => {
    const sorted = ["3.10.0", "3.9.0", "2026-07-07", "2026-01-01", "1", "01"].sort(
      compareVersions,
    );
    expect(sorted).toEqual(["01", "1", "3.9.0", "3.10.0", "2026-01-01", "2026-07-07"]);
  });

  it("picks 3.10.0 over 3.9.0", () => {
    snapshot("go", "3.9.0", ["GO:0006915"]);
    snapshot("go", "3.10.0", ["GO:0006915"]);
    const [r] = checkId("GO:0006915", "go", { how: "cache" });
    expect(r?.version).toBe("3.10.0");
  });
});

describe("cache mode on a source with no builder", () => {
  it("says cache mode is not available and names the supported modes", () => {
    const text =
      /cache mode is not available for pfam.*Supported modes: pattern, remote/;
    expect(() => checkId("PF00001", "pfam", { how: "cache" })).toThrow(
      MissingVersionError,
    );
    expect(() => checkId("PF00001", "pfam", { how: "cache" })).toThrow(text);
    expect(() =>
      checkId("PF00001", "pfam", { how: "cache", version: "2026-01-01" }),
    ).toThrow(MissingSnapshotError);
    expect(() =>
      checkId("PF00001", "pfam", { how: "cache", version: "2026-01-01" }),
    ).toThrow(text);
  });
});

describe("remote mode through checkId", () => {
  it("throws NoResolverError for a source with no resolver", () => {
    expect(() => checkId("COSV12345", "cosmic", { how: "remote" })).toThrow(
      NoResolverError,
    );
    expect(() => checkId("MONDO:0005148", "mondo", { how: "remote" })).toThrow(
      /checkIdAsync/,
    );
  });
});

describe("snapshots()", () => {
  it("skips stray files and lists each copy with its own count", () => {
    writeFileSync(join(cache, "stray.txt"), "not a source folder\n");
    snapshot("mondo", "sample", ["MONDO:0005148", "MONDO:0000001"]);
    const mondo = snapshots().filter((r) => r.source === "mondo");
    const bundled = mondo.find((r) => r.location === "bundled");
    expect(mondo.map((r) => r.location)).toEqual(["cache", "bundled"]);
    expect(mondo[0]?.nIds).toBe(2);
    expect(bundled?.nIds).toBeGreaterThan(2);
  });
});

describe("fuzzy matching counts code points", () => {
  it("measures an emoji as one edit", () => {
    expect(boundedLevenshtein(codePoints("A\u{1F600}"), codePoints("AB"), 1)).toBe(1);
    expect(fuzzySuggest("AB", fuzzyIndex(["AB\u{1F600}"]), 1)).toBe("AB\u{1F600}");
  });
});

describe("synthesize() arguments", () => {
  it("gives no rows for all-zero counts", () => {
    const zero = { nValid: 0, nRepairable: 0, nInvalid: 0, missing: 0 };
    expect(synthesize("mondo", zero)).toEqual([]);
  });

  it("gives exactly the requested missing rows", () => {
    const rows = synthesize("mondo", {
      nValid: 0,
      nRepairable: 0,
      nInvalid: 0,
      missing: 3,
    });
    expect(rows.map((r) => r.category)).toEqual(["missing", "missing", "missing"]);
  });

  it("rejects counts that are not non-negative integers", () => {
    expect(() => synthesize("mondo", { nValid: -1 })).toThrow(RangeError);
    expect(() => synthesize("mondo", { missing: 1.5 })).toThrow(RangeError);
    expect(() => synthesize("mondo", { nInvalid: "2" as never })).toThrow(TypeError);
  });

  it("accepts only pattern and cache", () => {
    expect(() => synthesize("mondo", { how: "remote" })).toThrow(InvalidModeError);
    expect(() => synthesize("mondo", { how: "existence" })).toThrow(InvalidModeError);
  });
});

describe("snapshot reuse", () => {
  it("reads a snapshot once and rereads it after it changes", () => {
    snapshot("go", "t4", ["GO:0006915"]);
    const first = snapshotSet("go", "t4");
    expect(snapshotSet("go", "t4")).toBe(first);
    writeFileSync(join(cache, "go", "t4.txt"), "GO:0006915\nGO:0008150\n");
    expect(snapshotSet("go", "t4").size).toBe(2);
  });

  it("gives every copy of a repeated input the same verdict", () => {
    const out = checkId(Array(50).fill("Trp53"), "hgnc", { how: "cache" });
    expect(new Set(out.map((r) => r.suggestion))).toEqual(new Set(["TP53"]));
  });
});
