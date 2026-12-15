// pull() and existence mode against the filesystem-free io stub of the browser
// build.

import { describe, expect, it, vi } from "vitest";

vi.mock("../src/io", async () => await import("../src/io.browser"));

const { checkId, checkIdAsync } = await import("../src/core");
const { MissingDependencyError } = await import("../src/errors");
const { pull } = await import("../src/pull");
const { resetRemoteTransport, setRemoteTransport } = await import("../src/remote");

describe("browser build", () => {
  it("pull() throws MissingDependencyError", async () => {
    await expect(pull("mondo")).rejects.toThrow(
      new MissingDependencyError(
        "pull() needs a filesystem and is not available in the browser; run it in Node",
      ),
    );
  });

  it("existence mode with a named version throws MissingDependencyError", () => {
    expect(() =>
      checkId("MONDO:0005148", "mondo", { how: "existence", version: "sample" }),
    ).toThrow(MissingDependencyError);
  });

  it("existence mode with no version goes live", async () => {
    setRemoteTransport({
      get: async () => ({ status: 200, body: { page: { totalElements: 1 } } }),
      post: async () => ({ status: 500, body: null }),
    });
    try {
      const [r] = await checkIdAsync("MONDO:0005148", "mondo", { how: "existence" });
      expect(r?.how).toBe("remote");
      expect(r?.valid).toBe(true);
    } finally {
      resetRemoteTransport();
    }
  });
});
