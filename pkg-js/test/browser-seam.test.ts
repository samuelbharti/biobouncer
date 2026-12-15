// The browser build swaps the io seam for the filesystem-free stub. Running the
// same source against that stub checks the browser errors without a bundle.

import { describe, expect, it, vi } from "vitest";

vi.mock("../src/io", async () => await import("../src/io.browser"));

const { checkId, checkIdAsync } = await import("../src/core");
const { MissingDependencyError, NoResolverError } = await import("../src/errors");
const { resetRemoteTransport, setRemoteTransport } = await import("../src/remote");

describe("browser seam (J7)", () => {
  it("cache mode throws MissingDependencyError with or without a version", () => {
    expect(() => checkId("MONDO:0005148", "mondo", { how: "cache" })).toThrow(
      MissingDependencyError,
    );
    expect(() =>
      checkId("MONDO:0005148", "mondo", { how: "cache", version: "sample" }),
    ).toThrow(MissingDependencyError);
  });

  it("remote mode on a source with no resolver throws NoResolverError", () => {
    expect(() => checkId("COSV12345", "cosmic", { how: "remote" })).toThrow(
      NoResolverError,
    );
  });

  it("remote mode skips the disk cache", async () => {
    let calls = 0;
    setRemoteTransport({
      get: async () => {
        calls++;
        return { status: 200, body: { page: { totalElements: 1 } } };
      },
      post: async () => ({ status: 500, body: null }),
    });
    try {
      for (let i = 0; i < 2; i++) {
        const [r] = await checkIdAsync("MONDO:0005148", "mondo", { how: "remote" });
        expect(r?.valid).toBe(true);
      }
      expect(calls).toBe(2);
    } finally {
      resetRemoteTransport();
    }
  });
});
