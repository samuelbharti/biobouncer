// The reason code of an invalid result, and the order in which codes win.
// Mirrors pkg-py/tests/test_reason.py. Every transport here is in memory.

import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, afterEach, beforeEach, describe, expect, it } from "vitest";
import { idSchema } from "../src/adapters/standard-schema";
import { checkId, checkIdAsync } from "../src/core";
import { REASONS } from "../src/pattern";
import {
  type RemoteResponse,
  resetRemoteTransport,
  setRemoteTransport,
} from "../src/remote";
import { report } from "../src/report";
import { resultDict } from "../src/schema";
import { synthesize } from "../src/synthesize";

beforeEach(() => {
  process.env.BIOBOUNCER_CACHE_DIR = mkdtempSync(join(tmpdir(), "biobouncer-reason-"));
});
afterEach(() => resetRemoteTransport());
afterAll(() => resetRemoteTransport());

/** A transport that answers every request with `res`. */
function serve(res: RemoteResponse): void {
  setRemoteTransport({ get: async () => res, post: async () => res });
}

/** A transport whose answer no resolver can read, so every lookup fails at once. */
function unreachable(): void {
  serve({ status: 418, body: null });
}

describe("reason codes", () => {
  it("are listed in precedence order", () => {
    expect(REASONS).toEqual([
      "wrong_prefix",
      "malformed",
      "species_mismatch",
      "not_current",
      "not_found",
    ]);
  });
});

describe("pattern mode", () => {
  it.each([
    ["GO:0006915", "wrong_prefix"],
    ["NCBITaxon:9606", "wrong_prefix"],
    ["hgnc.symbol:TP53", "wrong_prefix"],
    ["http://purl.obolibrary.org/obo/GO_0006915", "wrong_prefix"],
    ["http://identifiers.org/GO_0006915", "wrong_prefix"],
    ["http://example.org/obo/GO_0006915", "malformed"],
    ["GO:", "malformed"],
    ["1GO:0006915", "malformed"],
    ["GO :0006915", "malformed"],
    ["GO_0006915", "malformed"],
    ["MONDO:abc", "malformed"],
    ["mondo:abc", "malformed"],
    ["", "malformed"],
  ])("gives %j against mondo the reason %s", (value, reason) => {
    const [r] = checkId(value, "mondo");
    expect(r?.valid).toBe(false);
    expect(r?.reason).toBe(reason);
  });

  it("does not call an alt prefix a wrong prefix", () => {
    const [r] = checkId("Orphanet:abc", "orphanet");
    expect([r?.valid, r?.reason]).toEqual([false, "malformed"]);
  });

  it("gives no reason to a valid or missing value", () => {
    const out = checkId(["MONDO:0005148", null], "mondo");
    expect(out.map((r) => r.reason)).toEqual([null, null]);
  });

  it("gives species_mismatch for a well-formed id of another species", () => {
    const [r] = checkId("ENSMUSG00000059552", "ensembl", { species: "human" });
    expect(r?.reason).toBe("species_mismatch");
  });

  it("puts malformed before species_mismatch", () => {
    const [r] = checkId("ensmusg00000059552", "ensembl", { species: "human" });
    expect([r?.suggestion, r?.reason]).toEqual([null, "malformed"]);
  });
});

describe("cache and existence modes", () => {
  it("gives each kind of cache answer its reason", () => {
    const out = checkId(["tp53", "MLL", "TP52", "NOTAGENE"], "hgnc", { how: "cache" });
    expect(out.map((r) => [r.suggestion, r.reason])).toEqual([
      ["TP53", "malformed"],
      ["KMT2A", "not_current"],
      ["TP53", "not_found"],
      [null, "not_found"],
    ]);
  });

  it("gives the reason of the mode that answered", () => {
    const [r] = checkId("MONDO:9999999", "mondo", {
      how: "existence",
      version: "sample",
    });
    expect([r?.how, r?.reason]).toEqual(["cache", "not_found"]);
  });
});

describe("remote mode", () => {
  it("calls an inactive UniProt entry not_current", async () => {
    serve({ status: 200, body: { entryType: "Inactive" } });
    const [r] = await checkIdAsync("O99999", "uniprot", { how: "remote" });
    expect([r?.valid, r?.reason]).toEqual([false, "not_current"]);
  });

  it("calls an unknown UniProt accession not_found", async () => {
    serve({ status: 404, body: null });
    const [r] = await checkIdAsync("O99998", "uniprot", { how: "remote" });
    expect([r?.valid, r?.reason]).toEqual([false, "not_found"]);
  });

  it("gives the same reason from the remote cache", async () => {
    serve({ status: 200, body: { entryType: "Inactive" } });
    const [first] = await checkIdAsync("O99999", "uniprot", { how: "remote" });
    unreachable();
    const [second] = await checkIdAsync("O99999", "uniprot", { how: "remote" });
    expect([first?.reason, second?.reason]).toEqual(["not_current", "not_current"]);
  });

  it("puts species_mismatch before not_current", async () => {
    // A secondary accession of a human entry, checked as mouse.
    serve({
      status: 200,
      body: {
        primaryAccession: "P04637",
        entryType: "UniProtKB reviewed (Swiss-Prot)",
        organism: { taxonId: 9606 },
      },
    });
    const [r] = await checkIdAsync("Q15086", "uniprot", {
      how: "remote",
      species: "mouse",
    });
    expect([r?.suggestion, r?.reason]).toEqual([null, "species_mismatch"]);
  });

  it("calls an absent Ensembl id of another species species_mismatch", async () => {
    serve({ status: 400, body: null });
    const [r] = await checkIdAsync("ENSG00000000000", "ensembl", {
      how: "remote",
      species: "mus_musculus",
    });
    expect([r?.valid, r?.reason]).toEqual([false, "species_mismatch"]);
  });

  it("keeps a malformed input malformed when its repair cannot be checked", async () => {
    unreachable();
    const [r] = await checkIdAsync("mondo:5148", "mondo", {
      how: "remote",
      onError: "indeterminate",
    });
    expect([r?.valid, r?.error, r?.reason]).toEqual([false, null, "malformed"]);
  });

  it("gives no reason to an indeterminate value", async () => {
    unreachable();
    const [r] = await checkIdAsync("MONDO:0005148", "mondo", {
      how: "remote",
      onError: "indeterminate",
    });
    expect(r?.valid).toBeNull();
    expect(r?.error).not.toBeNull();
    expect(r?.reason).toBeNull();
  });
});

describe("the reason in other outputs", () => {
  it("is written after suggestion_kind in the wire form", () => {
    const [r] = checkId("GO:0006915", "mondo");
    if (r === undefined) throw new Error("expected one result");
    const d = resultDict(r);
    const keys = Object.keys(d);
    expect(keys.indexOf("reason")).toBe(keys.indexOf("suggestion_kind") + 1);
    expect(d.reason).toBe("wrong_prefix");
  });

  it("is in each report row", () => {
    const rows = report(["TP53", "MLL", "notagene", null], "hgnc", {
      how: "cache",
    }).toRows();
    expect(rows.map((row) => row.reason)).toEqual([
      null,
      "not_current",
      "not_found",
      null,
    ]);
  });

  it("matches checkId in every synthesized row", () => {
    for (const [source, how] of [
      ["mondo", "pattern"],
      ["hgnc", "cache"],
    ] as const) {
      const version = how === "cache" ? "sample" : null;
      for (const row of synthesize(source, { how, version })) {
        const [r] = checkId([row.input], source, { how, version });
        expect(row.reason).toBe(r?.reason ?? null);
      }
    }
  });

  it("leaves the adapter message unchanged", () => {
    const out = idSchema("mondo")["~standard"].validate("GO:0006915");
    expect(out).toEqual({
      issues: [{ message: "'GO:0006915' is not a valid mondo id" }],
    });
  });
});
