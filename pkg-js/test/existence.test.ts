// Existence mode picks its path the way R and Python do: the named snapshot, else
// the pinned or newest installed snapshot that is not the sample, else live, else
// a pattern check. Each result's how names the mode that answered.

import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { checkId } from "../src/core";
import { MissingSnapshotError } from "../src/errors";
import { report } from "../src/report";

process.env.BIOBOUNCER_CACHE_DIR = mkdtempSync(join(tmpdir(), "biobouncer-exist-"));

describe("existence mode", () => {
  it("answers from a snapshot when a version is named, and how says cache", () => {
    const r = checkId("MONDO:0005148", "mondo", {
      how: "existence",
      version: "sample",
    })[0];
    expect(r?.valid).toBe(true);
    expect(r?.version).toBe("sample");
    expect(r?.how).toBe("cache");
  });

  it("throws for a named version that is not installed, never going live", () => {
    expect(() =>
      checkId("MONDO:0005148", "mondo", { how: "existence", version: "2099-01-01" }),
    ).toThrow(MissingSnapshotError);
  });

  it("answers from the pinned snapshot when no version is named", () => {
    const r = checkId("TP53", "hgnc", { how: "existence" })[0];
    expect(r?.how).toBe("cache");
    expect(r?.version).toBe("2026-07-07");
  });

  it("goes live when only the sample is installed and the source has a resolver", () => {
    expect(() => checkId("MONDO:0005148", "mondo", { how: "existence" })).toThrow(
      /needs the network/,
    );
  });

  it("degrades to a pattern check when the source has no resolver", () => {
    const r = checkId("BSYNRYMUTXBXSQ-UHFFFAOYSA-N", "inchikey", {
      how: "existence",
    })[0];
    expect(r?.valid).toBe(true);
    expect(r?.version).toBeNull();
    expect(r?.how).toBe("pattern");
  });

  it("records the answering mode on a report", () => {
    expect(report(["TP53"], "hgnc", { how: "existence" }).how).toBe("cache");
    expect(report(["COSM476"], "cosmic", { how: "existence" }).how).toBe("pattern");
  });
});
