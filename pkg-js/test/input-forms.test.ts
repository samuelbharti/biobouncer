// Input forms (F1 to F4): surrounding whitespace, CURIE and IRI spellings,
// versioned and isoform ids, and one-letter HGVS protein changes. The shared
// test cases hold the expected answers; these tests pin the rules those cases
// do not spell out.

import { describe, expect, it } from "vitest";
import { checkId } from "../src/core";
import { baseId, canonicalForm, threeLetter, trim } from "../src/pattern";
import { getSource, sources } from "../src/registry";

describe("surrounding whitespace (F1)", () => {
  // The 26 trimmed code points: Unicode White_Space plus U+FEFF.
  const TRIMMED = [
    0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x20, 0x85, 0xa0, 0x1680, 0x2000, 0x2001, 0x2002,
    0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a, 0x2028, 0x2029,
    0x202f, 0x205f, 0x3000, 0xfeff,
  ];

  it.each(TRIMMED.map((c) => [c.toString(16), String.fromCodePoint(c)]))(
    "trims U+%s on either side",
    (_hex, ch) => {
      expect(trim(`${ch}TP53${ch}`)).toBe("TP53");
      const [r] = checkId(`${ch}MONDO:0005148`, "mondo");
      expect(r?.valid).toBe(false);
      expect(r?.suggestion).toBe("MONDO:0005148");
      expect(r?.suggestionKind).toBe("format");
    },
  );

  it("leaves a zero width space and inner whitespace alone", () => {
    expect(trim("\u200bTP53")).toBe("\u200bTP53");
    expect(trim(" T P53 ")).toBe("T P53");
    const [r] = checkId("\u200bMONDO:0005148", "mondo");
    expect(r?.suggestion).toBeNull();
  });

  it("treats a whitespace-only value like the empty string: invalid, no suggestion", () => {
    const out = checkId(["", "   ", "\t"], "mondo");
    expect(out.map((r) => [r.valid, r.suggestion])).toEqual([
      [false, null],
      [false, null],
      [false, null],
    ]);
  });

  it("suggests the trimmed value's own repair when it needs more", () => {
    const [r] = checkId(" mondo:5148 ", "mondo");
    expect(r?.suggestion).toBe("MONDO:0005148");
  });
});

describe("CURIE and IRI forms (F2)", () => {
  it.each([
    ["mondo", "MONDO_0005148", "MONDO:0005148"],
    ["mondo", "https://purl.obolibrary.org/obo/MONDO_0005148", "MONDO:0005148"],
    ["mondo", "http://identifiers.org/MONDO_0005148", "MONDO:0005148"],
    ["ncit", "ncit:c3224", "NCIT:C3224"],
    ["orphanet", "Orphanet_558", "ORPHA:558"],
    ["efo", "https://www.ebi.ac.uk/efo/EFO_0000400", "EFO:0000400"],
  ])("%s %s suggests %s", (source, input, expected) => {
    const [r] = checkId(input, source);
    expect(r?.valid).toBe(false);
    expect(r?.suggestion).toBe(expected);
    expect(r?.suggestionKind).toBe("format");
  });

  it("needs a prefix after an IRI base and a listed base", () => {
    expect(
      checkId("http://purl.obolibrary.org/obo/0005148", "mondo")[0]?.suggestion,
    ).toBe(null);
    expect(
      checkId("http://example.org/obo/MONDO_0005148", "mondo")[0]?.suggestion,
    ).toBe(null);
  });
});

describe("versioned and isoform ids (F3)", () => {
  it("keeps the form given and strips the suffix for the base id", () => {
    const ensembl = getSource("ensembl");
    const uniprot = getSource("uniprot");
    expect(checkId("ENSG00000139618.15", "ensembl")[0]?.normalized).toBe(
      "ENSG00000139618.15",
    );
    expect(baseId(ensembl, "ENSG00000139618.15")).toBe("ENSG00000139618");
    expect(baseId(uniprot, "P04637-2")).toBe("P04637");
    expect(baseId(getSource("mondo"), "MONDO:0005148")).toBe("MONDO:0005148");
  });

  it("leaves every spec example unchanged by its base id rule", () => {
    for (const key of sources()) {
      const spec = getSource(key);
      if (spec.example) expect(baseId(spec, spec.example)).toBe(spec.example);
    }
  });
});

describe("one-letter HGVS protein changes (F4)", () => {
  const spec = getSource("hgvs");
  const block = spec.protein_one_letter;

  it("converts every example in the spec to its three-letter form", () => {
    if (!block) throw new Error("hgvs has no protein_one_letter block");
    const examples = Object.entries(block.examples ?? {});
    expect(examples.length).toBeGreaterThan(0);
    for (const [input, expected] of examples) {
      expect(threeLetter(block, input)).toBe(expected);
      expect(canonicalForm(spec, input)).toBe(expected);
    }
  });

  it("leaves the bracketed gene and the keywords alone", () => {
    expect(checkId("NP_000537.3(TP53):p.R175H", "hgvs")[0]?.normalized).toBe(
      "NP_000537.3(TP53):p.Arg175His",
    );
    expect(checkId("NP_003997.1:p.W26*", "hgvs")[0]?.normalized).toBe(
      "NP_003997.1:p.Trp26Ter",
    );
  });

  it("suggests the three-letter form of a trimmed one-letter value", () => {
    const [r] = checkId(" NP_000537.3:p.R175H ", "hgvs");
    expect(r?.suggestion).toBe("NP_000537.3:p.Arg175His");
    expect(r?.suggestionKind).toBe("format");
  });
});
