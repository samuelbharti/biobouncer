// Species values (T2, F6): a species-aware source takes a name, a common name,
// or a taxon id as a number or a digit string, and anything else throws
// UnknownSpeciesError. A species given to a source without species is dropped
// with one SpeciesIgnoredWarning per call.

import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  type MockInstance,
  vi,
} from "vitest";
import { idSchema } from "../src/adapters/standard-schema";
import { checkId, checkIdAsync, isValidId } from "../src/core";
import { UnknownSpeciesError } from "../src/errors";
import { report } from "../src/report";

process.env.BIOBOUNCER_CACHE_DIR = mkdtempSync(join(tmpdir(), "biobouncer-species-"));

const ACCEPTED =
  "Use one of: homo_sapiens (human, taxon 9606), mus_musculus (mouse, taxon 10090), " +
  "rattus_norvegicus (rat, taxon 10116), danio_rerio (zebrafish, taxon 7955), " +
  "gallus_gallus (chicken, taxon 9031), bos_taurus (cow, taxon 9913), " +
  "sus_scrofa (pig, taxon 9823), canis_lupus_familiaris (dog, taxon 9615).";

let warn: MockInstance<typeof process.emitWarning>;
beforeEach(() => {
  warn = vi.spyOn(process, "emitWarning").mockImplementation(() => {});
});
afterEach(() => warn.mockRestore());

function speciesWarnings(): unknown[][] {
  return warn.mock.calls.filter(
    (call) => (call as unknown[])[1] === "SpeciesIgnoredWarning",
  );
}

describe("species values", () => {
  it.each([
    ["mus_musculus"],
    ["MUS_MUSCULUS"],
    ["mouse"],
    ["Mouse"],
    [10090],
    ["10090"],
  ])("reads %j as mus_musculus", (species) => {
    const [r] = checkId("ENSMUSG00000059552", "ensembl", { species });
    expect(r?.valid).toBe(true);
    expect(r?.species).toBe("mus_musculus");
  });

  it("checks the species against the base id of a versioned id", () => {
    expect(isValidId("ENSMUSG00000059552.3", "ensembl", { species: "human" })).toBe(
      false,
    );
    expect(isValidId("ENSMUSG00000059552.3", "ensembl", { species: "mouse" })).toBe(
      true,
    );
  });

  it("quotes an unknown name and lists what the source accepts", () => {
    expect(() =>
      checkId("ENSG00000139618", "ensembl", { species: "platypus" }),
    ).toThrow(
      new UnknownSpeciesError(`Unknown species 'platypus' for 'ensembl'. ${ACCEPTED}`),
    );
  });

  it("prints an unknown taxon bare", () => {
    expect(() => checkId("ENSG00000139618", "ensembl", { species: 12345 })).toThrow(
      `Unknown species 12345 for 'ensembl'. ${ACCEPTED}`,
    );
  });

  it("throws for a value that is neither a name nor a whole taxon", () => {
    for (const species of [9606.5, "", " human", true]) {
      expect(() => checkId("P04637", "uniprot", { species: species as never })).toThrow(
        UnknownSpeciesError,
      );
    }
  });

  it("throws before any lookup in remote mode", async () => {
    await expect(
      checkIdAsync("P04637", "uniprot", { how: "remote", species: "platypus" }),
    ).rejects.toBeInstanceOf(UnknownSpeciesError);
  });
});

describe("a species for a source without species", () => {
  it("is dropped from the result with one warning per call", () => {
    const out = checkId(["MONDO:0005148", "MONDO:0005149"], "mondo", {
      species: "homo_sapiens",
    });
    expect(out.map((r) => r.species)).toEqual([null, null]);
    expect(speciesWarnings()).toEqual([
      [
        "The species argument is ignored for 'mondo', which does not check species.",
        "SpeciesIgnoredWarning",
      ],
    ]);
  });

  it("warns once for a report too", () => {
    report(["TP53", "BRCA1"], "hgnc", { species: 9606 });
    expect(speciesWarnings()).toHaveLength(1);
  });

  it("does not warn when no species is given", () => {
    checkId("MONDO:0005148", "mondo");
    expect(speciesWarnings()).toEqual([]);
  });
});

describe("idSchema reads the species once", () => {
  it("throws for an unknown species when the schema is built", () => {
    expect(() => idSchema("ensembl", { species: "platypus" })).toThrow(
      UnknownSpeciesError,
    );
  });

  it("warns once when the schema is built, not on every value", () => {
    const schema = idSchema("mondo", { species: "human" });
    schema["~standard"].validate("MONDO:0005148");
    schema["~standard"].validate("MONDO:0005149");
    expect(speciesWarnings()).toHaveLength(1);
  });
});
