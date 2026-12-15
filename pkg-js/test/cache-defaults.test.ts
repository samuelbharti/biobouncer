// Cache and existence defaults (D2, D3, D4): with no version, cache mode reads the
// pinned snapshot, else the newest installed one that is not the sample, and
// never falls back to the sample. A named version that is not installed throws in
// both modes.

import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { checkId } from "../src/core";
import { MissingSnapshotError, MissingVersionError } from "../src/errors";

let cache = "";
beforeEach(() => {
  cache = mkdtempSync(join(tmpdir(), "biobouncer-defaults-"));
  process.env.BIOBOUNCER_CACHE_DIR = cache;
});

function snapshot(source: string, version: string, ids: string[]): void {
  mkdirSync(join(cache, source), { recursive: true });
  writeFileSync(join(cache, source, `${version}.txt`), `${ids.join("\n")}\n`);
}

describe("cache mode with no version", () => {
  it("does not fall back to the bundled sample", () => {
    expect(() => checkId("MONDO:0005148", "mondo", { how: "cache" })).toThrow(
      new MissingSnapshotError(
        "No snapshot of 'mondo' is installed. Run pull('mondo') to download one, " +
          'or pass { version: "sample" } to use the small bundled sample.',
      ),
    );
  });

  it("uses the sample when it is named", () => {
    const [r] = checkId("MONDO:0005148", "mondo", { how: "cache", version: "sample" });
    expect(r?.valid).toBe(true);
    expect(r?.version).toBe("sample");
  });

  it("uses the newest downloaded snapshot", () => {
    snapshot("mondo", "2026-01-01", ["MONDO:0000001"]);
    snapshot("mondo", "2026-06-01", ["MONDO:0005148"]);
    const [r] = checkId("MONDO:0005148", "mondo", { how: "cache" });
    expect(r?.valid).toBe(true);
    expect(r?.version).toBe("2026-06-01");
  });

  it("uses the pinned version when it is installed, even if a newer one is", () => {
    snapshot("hgnc", "2027-01-01", ["TP53"]);
    const [r] = checkId("TP53", "hgnc", { how: "cache" });
    expect(r?.version).toBe("2026-07-07");
  });

  it("keeps the not-available message for a source with no builder", () => {
    expect(() => checkId("PF00001", "pfam", { how: "cache" })).toThrow(
      MissingVersionError,
    );
  });
});

describe("a named version that is not installed", () => {
  const message =
    "No snapshot for 'mondo' version '2099-01-01'. Installed versions: sample. " +
    "Run pull('mondo') to download one.";

  it("throws in cache mode", () => {
    expect(() =>
      checkId("MONDO:0005148", "mondo", { how: "cache", version: "2099-01-01" }),
    ).toThrow(new MissingSnapshotError(message));
  });

  it("throws in existence mode instead of going live", () => {
    expect(() =>
      checkId("MONDO:0005148", "mondo", { how: "existence", version: "2099-01-01" }),
    ).toThrow(new MissingSnapshotError(message));
  });

  it("says pull() cannot help for a source with no builder", () => {
    snapshot("pfam", "2026-01-01", ["PF00001"]);
    expect(() =>
      checkId("PF00001", "pfam", { how: "cache", version: "2026-02-02" }),
    ).toThrow(
      "No snapshot for 'pfam' version '2026-02-02'. Installed versions: 2026-01-01. " +
        "This source has no snapshot builder, so pull() cannot download one.",
    );
  });
});

describe("existence mode with no version", () => {
  it("answers from a downloaded snapshot, and how says cache", () => {
    snapshot("mondo", "2026-06-01", ["MONDO:0005148"]);
    const [r] = checkId("MONDO:0005148", "mondo", { how: "existence" });
    expect(r?.how).toBe("cache");
    expect(r?.version).toBe("2026-06-01");
  });
});
