// Remote behaviour added with safe repair (T5, F5, F8): Mutalyzer ERETR,
// onError and refresh on isValidId, concurrent lookups through
// BIOBOUNCER_REMOTE_WORKERS, and NCBI spacing by host and key. Every transport
// here is in memory; nothing touches the network.

import { existsSync, mkdtempSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { checkIdAsync, isValidIdAsync } from "../src/core";
import { RemoteError } from "../src/errors";
import {
  minIntervalMs,
  type RemoteResponse,
  remoteWorkers,
  resetRemoteTransport,
  setRemoteTransport,
} from "../src/remote";
import { reportAsync } from "../src/report";

let cache = "";
beforeEach(() => {
  cache = mkdtempSync(join(tmpdir(), "biobouncer-rforms-"));
  process.env.BIOBOUNCER_CACHE_DIR = cache;
});
afterEach(() => {
  resetRemoteTransport();
  delete process.env.BIOBOUNCER_REMOTE_WORKERS;
});

function serving(answer: (url: string) => RemoteResponse | Promise<RemoteResponse>) {
  const urls: string[] = [];
  setRemoteTransport({
    get: async (url) => {
      urls.push(url);
      return answer(url);
    },
    post: async (url) => {
      urls.push(url);
      return answer(url);
    },
  });
  return urls;
}

function cachedFiles(): string[] {
  const root = join(cache, "remote");
  if (!existsSync(root)) return [];
  return readdirSync(root, { recursive: true })
    .map(String)
    .filter((n) => n.endsWith(".json"));
}

const ERETR = {
  status: 422,
  body: { custom: { errors: [{ code: "ERETR", details: "Unable to retrieve" }] } },
};

describe("Mutalyzer could not fetch the reference (T5)", () => {
  it("raises a RemoteError, and never caches the answer", async () => {
    serving(() => ERETR);
    await expect(
      checkIdAsync("NM_000546.6:c.743G>A", "hgvs", { how: "remote" }),
    ).rejects.toThrow(
      new RemoteError("Mutalyzer could not retrieve the reference sequence (ERETR)."),
    );
    expect(cachedFiles()).toEqual([]);
  });

  it("is indeterminate under onError indeterminate", async () => {
    serving(() => ERETR);
    const [r] = await checkIdAsync("NM_000546.6:c.743G>A", "hgvs", {
      how: "remote",
      onError: "indeterminate",
    });
    expect(r?.valid).toBeNull();
    expect(r?.error).toContain("ERETR");
    expect(cachedFiles()).toEqual([]);
  });

  it("keeps any other 422 invalid, and caches it", async () => {
    serving(() => ({
      status: 422,
      body: { custom: { errors: [{ code: "ESEQUENCEMISMATCH" }] } },
    }));
    const [r] = await checkIdAsync("NM_000546.6:c.743G>A", "hgvs", { how: "remote" });
    expect(r?.valid).toBe(false);
    expect(cachedFiles()).toHaveLength(1);
  });

  it("sends the three-letter form of a one-letter protein change", async () => {
    const urls = serving(() => ({ status: 200, body: null }));
    const [r] = await checkIdAsync("NP_000537.3:p.R175H", "hgvs", { how: "remote" });
    expect(urls).toEqual([
      "https://mutalyzer.nl/api/normalize/NP_000537.3%3Ap.Arg175His",
    ]);
    expect(r?.normalized).toBe("NP_000537.3:p.Arg175His");
  });
});

describe("onError and refresh on isValidIdAsync (F5)", () => {
  it("gives null for an id whose check could not complete", async () => {
    serving(() => ({ status: 503, body: null }));
    const out = await isValidIdAsync(["GO:0008150", null], "go", {
      how: "remote",
      onError: "indeterminate",
    });
    expect(out).toEqual([null, null]);
  });

  it("passes refresh through to skip the cached answer", async () => {
    const urls = serving(() => ({ status: 200, body: { page: { totalElements: 1 } } }));
    await isValidIdAsync("GO:0008150", "go", { how: "remote" });
    await isValidIdAsync("GO:0008150", "go", { how: "remote" });
    expect(urls).toHaveLength(1);
    expect(
      await isValidIdAsync("GO:0008150", "go", { how: "remote", refresh: true }),
    ).toBe(true);
    expect(urls).toHaveLength(2);
  });

  it("records the answering mode on an async report", async () => {
    serving(() => ({ status: 200, body: { page: { totalElements: 1 } } }));
    const r = await reportAsync(["MONDO:0005148"], "mondo", { how: "existence" });
    expect(r.how).toBe("remote");
  });
});

describe("concurrent lookups (F8)", () => {
  it("reads BIOBOUNCER_REMOTE_WORKERS, with 1 as the default", () => {
    expect(remoteWorkers()).toBe(1);
    for (const [raw, n] of [
      ["4", 4],
      [" 8 ", 8],
      ["0", 1],
      ["-3", 1],
      ["many", 1],
      ["2.5", 1],
      ["", 1],
    ] as const) {
      process.env.BIOBOUNCER_REMOTE_WORKERS = raw;
      expect(remoteWorkers()).toBe(n);
    }
  });

  async function peak(workers: string | null, ids: string[]): Promise<number> {
    if (workers !== null) process.env.BIOBOUNCER_REMOTE_WORKERS = workers;
    let active = 0;
    let most = 0;
    serving(async () => {
      active++;
      most = Math.max(most, active);
      await new Promise((r) => setTimeout(r, 5));
      active--;
      return { status: 200, body: { page: { totalElements: 1 } } };
    });
    const out = await checkIdAsync(ids, "go", { how: "remote", refresh: true });
    expect(out.map((r) => r.input)).toEqual(ids);
    expect(out.every((r) => r.valid === true)).toBe(true);
    return most;
  }

  const ids = Array.from({ length: 10 }, (_, i) => `GO:000000${i}`);

  it("looks ids up one at a time by default", async () => {
    expect(await peak(null, ids)).toBe(1);
  });

  it("keeps up to the worker count in flight, and the input order", async () => {
    expect(await peak("3", ids)).toBe(3);
  });

  it("throws the first error after the lookups in flight finish", async () => {
    process.env.BIOBOUNCER_REMOTE_WORKERS = "4";
    const urls = serving((url) =>
      url.includes("GO%3A0000003") || url.includes("GO:0000003")
        ? { status: 418, body: null }
        : { status: 200, body: { page: { totalElements: 1 } } },
    );
    await expect(checkIdAsync(ids, "go", { how: "remote" })).rejects.toBeInstanceOf(
      RemoteError,
    );
    expect(urls.length).toBeLessThan(ids.length);
  });
});

describe("NCBI spacing (F8)", () => {
  it("spaces E-utilities to ten a second only for a request with a key", () => {
    expect(minIntervalMs("eutils.ncbi.nlm.nih.gov", true)).toBe(100);
    expect(minIntervalMs("eutils.ncbi.nlm.nih.gov", false)).toBeCloseTo(1000 / 3);
  });

  it("keeps other NCBI services at three a second, keyed or not", () => {
    expect(minIntervalMs("api.ncbi.nlm.nih.gov", true)).toBeCloseTo(1000 / 3);
    expect(minIntervalMs("ncbi.nlm.nih.gov", false)).toBeCloseTo(1000 / 3);
  });

  it("does not space other hosts", () => {
    expect(minIntervalMs("www.ebi.ac.uk", true)).toBe(0);
    expect(minIntervalMs("notncbi.nlm.nih.gov", false)).toBe(0);
  });
});
