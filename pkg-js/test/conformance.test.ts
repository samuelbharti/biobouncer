// Run the shared test cases against the JS package. This is the cross-language
// check: R, Python, and JS give the same `valid` value, suggestion, suggestion
// kind, and reason for every case. The offline set holds pattern, cache, and
// existence cases; the remote set runs in remote.test.ts.

import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { assertCase, loadCases } from "./_corpus";

const here = dirname(fileURLToPath(import.meta.url));
const CASES = loadCases(join(here, "..", "src", "_data", "corpus"));

describe("shared test cases (offline)", () => {
  it("loads at least one case", () => {
    expect(CASES.length).toBeGreaterThan(0);
  });

  it.each(CASES)("$source_db $how $input", async (c) => {
    await assertCase(c, false);
  });
});
