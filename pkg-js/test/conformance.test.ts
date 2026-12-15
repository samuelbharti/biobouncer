// Run the shared cross-language conformance corpus against the JS package. This
// is the parity check: R, Python, and JS produce the same verdict, suggestion,
// suggestion kind, and reason for every case. The offline corpus holds pattern, cache,
// and existence cases; the remote corpus runs in remote.test.ts.

import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { assertCase, loadCases } from "./_corpus";

const here = dirname(fileURLToPath(import.meta.url));
const CASES = loadCases(join(here, "..", "src", "_data", "corpus"));

describe("conformance (offline)", () => {
  it("the corpus is not empty", () => {
    expect(CASES.length).toBeGreaterThan(0);
  });

  it.each(CASES)("$source_db $how $input", async (c) => {
    await assertCase(c, false);
  });
});
