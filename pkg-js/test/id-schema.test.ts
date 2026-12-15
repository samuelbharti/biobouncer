// idSchema (F5, F8, F9): the source, mode, and onError are checked when the
// schema is built; pattern and cache modes validate synchronously; messages
// name the suggestion; onError and refresh pass through.

import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { idSchema } from "../src/adapters/standard-schema";
import { InvalidModeError, InvalidOnError, UnknownSourceError } from "../src/errors";
import { resetRemoteTransport, setRemoteTransport } from "../src/remote";

process.env.BIOBOUNCER_CACHE_DIR = mkdtempSync(join(tmpdir(), "biobouncer-idschema-"));

afterEach(() => resetRemoteTransport());

function issues(out: unknown): string[] {
  const r = out as { issues?: ReadonlyArray<{ message: string }> };
  return (r.issues ?? []).map((i) => i.message);
}

describe("checks when the schema is built", () => {
  it("throws for an unknown source, mode, or onError", () => {
    expect(() => idSchema("not_a_source")).toThrow(UnknownSourceError);
    expect(() => idSchema("mondo", { how: "live" as never })).toThrow(InvalidModeError);
    expect(() => idSchema("mondo", { onError: "skip" as never })).toThrow(
      InvalidOnError,
    );
  });
});

describe("synchronous validation", () => {
  it("returns a plain result in pattern and cache modes", () => {
    for (const how of ["pattern", "cache"] as const) {
      const out = idSchema("hgnc", { how, version: "sample" })["~standard"].validate(
        "TP53",
      );
      expect(out instanceof Promise).toBe(false);
      expect(out).toEqual({ value: "TP53" });
    }
  });

  it("returns a Promise in remote and existence modes", async () => {
    setRemoteTransport({
      get: async () => ({ status: 200, body: { page: { totalElements: 1 } } }),
      post: async () => ({ status: 500, body: null }),
    });
    for (const how of ["remote", "existence"] as const) {
      const out = idSchema("mondo", { how })["~standard"].validate("MONDO:0005148");
      expect(out instanceof Promise).toBe(true);
      expect(await out).toEqual({ value: "MONDO:0005148" });
    }
  });
});

describe("messages (F9)", () => {
  it("names the suggestion when there is one", () => {
    const schema = idSchema("hgnc", { how: "cache", version: "sample" });
    expect(issues(schema["~standard"].validate("MLL"))).toEqual([
      "'MLL' is not a valid hgnc id; did you mean KMT2A?",
    ]);
    expect(issues(schema["~standard"].validate("NOTAGENEZZZ"))).toEqual([
      "'NOTAGENEZZZ' is not a valid hgnc id",
    ]);
  });

  it("says when a remote check could not complete", async () => {
    setRemoteTransport({
      get: async () => ({ status: 503, body: null }),
      post: async () => ({ status: 503, body: null }),
    });
    const schema = idSchema("mondo", {
      how: "remote",
      onError: "indeterminate",
      refresh: true,
    });
    expect(issues(await schema["~standard"].validate("MONDO:0005148"))).toEqual([
      "'MONDO:0005148' could not be checked against mondo: OLS returned unexpected status 503",
    ]);
  });

  it("passes a missing value and rejects a non-string", () => {
    const schema = idSchema("mondo");
    expect(schema["~standard"].validate(null)).toEqual({ value: null });
    expect(issues(schema["~standard"].validate(42))).toEqual([
      "expected a string identifier",
    ]);
  });
});

describe("refresh passes through (F5)", () => {
  it("skips the cached answer", async () => {
    let calls = 0;
    setRemoteTransport({
      get: async () => {
        calls++;
        return { status: 200, body: { page: { totalElements: 1 } } };
      },
      post: async () => ({ status: 500, body: null }),
    });
    const cached = idSchema("go", { how: "remote" });
    const fresh = idSchema("go", { how: "remote", refresh: true });
    await cached["~standard"].validate("GO:0008150");
    await cached["~standard"].validate("GO:0008150");
    expect(calls).toBe(1);
    await fresh["~standard"].validate("GO:0008150");
    expect(calls).toBe(2);
  });
});
