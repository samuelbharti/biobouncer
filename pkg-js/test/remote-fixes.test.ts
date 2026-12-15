// Remote mode: unreadable 200 answers, the trimmed disk cache, collision-free
// cache names, retired and secondary ids, NCBI parity, custom transports, and the
// TTL warning. Every transport here is in memory; nothing touches the network.

import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { checkIdAsync } from "../src/core";
import { RemoteError } from "../src/errors";
import {
  type RemoteResponse,
  remoteCacheName,
  resetRemoteTransport,
  setRemoteTransport,
} from "../src/remote";

let cache = "";
beforeEach(() => {
  cache = mkdtempSync(join(tmpdir(), "biobouncer-rfix-"));
  process.env.BIOBOUNCER_CACHE_DIR = cache;
});
afterEach(() => {
  resetRemoteTransport();
  vi.useRealTimers();
  delete process.env.NCBI_API_KEY;
  delete process.env.NCBI_EMAIL;
  delete process.env.BIOBOUNCER_REMOTE_TTL;
});
afterAll(() => resetRemoteTransport());

/** A transport that answers every request with `res` and counts the calls. */
function serving(res: RemoteResponse | ((url: string) => RemoteResponse)) {
  const urls: string[] = [];
  setRemoteTransport({
    get: async (url) => {
      urls.push(url);
      return typeof res === "function" ? res(url) : res;
    },
    post: async (url) => {
      urls.push(url);
      return typeof res === "function" ? res(url) : res;
    },
  });
  return urls;
}

function cachedFiles(): string[] {
  const root = join(cache, "remote");
  if (!existsSync(root)) return [];
  return readdirSync(root, { recursive: true })
    .map(String)
    .filter((n) => n.endsWith(".json"))
    .map((n) => join(root, n));
}

function cachedRecord(): { status: number; body: unknown; url: string } {
  const [file] = cachedFiles();
  if (file === undefined) throw new Error("expected one cache file");
  return JSON.parse(readFileSync(file, "utf8"));
}

describe("a 200 that does not answer is indeterminate (S1)", () => {
  const cases: Array<[string, string, unknown]> = [
    ["mondo", "MONDO:0005148", null],
    ["mondo", "MONDO:0005148", { page: { totalElements: "1" } }],
    ["hgnc", "TP53", null],
    ["hgnc", "TP53", { response: { numFound: 1, docs: [{ status: "Approved" }] } }],
    ["uniprot", "P04637", {}],
    ["refseq", "NM_000546.6", { header: {} }],
    ["clinvar", "VCV000012345", { esearchresult: {} }],
    ["mirbase", "MIMAT0000001", {}],
    ["opentargets", "ENSG00000139618", { data: null, errors: [{ message: "boom" }] }],
    ["opentargets", "ENSG00000139618", { data: null }],
    ["dbsnp", "rs7412", {}],
  ];

  it.each(cases)("%s %s with body %j", async (source, id, body) => {
    serving({ status: 200, body });
    const [r] = await checkIdAsync(id, source, {
      how: "remote",
      onError: "indeterminate",
    });
    expect(r?.valid).toBeNull();
    expect(r?.error).toMatch(/200/);
    expect(cachedFiles()).toEqual([]);
    await expect(checkIdAsync(id, source, { how: "remote" })).rejects.toBeInstanceOf(
      RemoteError,
    );
  });

  it("still reads a null Open Targets target as absent", async () => {
    serving({ status: 200, body: { data: { target: null } } });
    const [r] = await checkIdAsync("ENSG00000139618", "opentargets", { how: "remote" });
    expect(r?.valid).toBe(false);
    expect(r?.error).toBeNull();
  });

  it("ignores and refetches a cached entry it cannot read", async () => {
    const path = join(
      cache,
      "remote",
      "ols",
      "mondo",
      remoteCacheName("MONDO:0005148"),
    );
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(
      path,
      JSON.stringify({ status: 200, body: null, fetched_at: "2026-01-01T00:00:00Z" }),
    );
    const urls = serving({ status: 200, body: { page: { totalElements: 1 } } });
    const [r] = await checkIdAsync("MONDO:0005148", "mondo", { how: "remote" });
    expect(r?.valid).toBe(true);
    expect(urls).toHaveLength(1);
  });
});

describe("the disk cache keeps only what the verdict reads (J1)", () => {
  it("shrinks a large UniProt entry and still gives the same verdict", async () => {
    const big = {
      primaryAccession: "P04637",
      entryType: "UniProtKB reviewed (Swiss-Prot)",
      organism: { taxonId: 9606, scientificName: "Homo sapiens" },
      sequence: { value: "M".repeat(50_000) },
    };
    const urls = serving({ status: 200, body: big });
    const first = await checkIdAsync("P04637", "uniprot", { how: "remote" });
    const [file] = cachedFiles();
    expect(file).toBeDefined();
    expect(statSync(file as string).size).toBeLessThan(300);
    expect(cachedRecord().body).toEqual({
      primaryAccession: "P04637",
      entryType: "UniProtKB reviewed (Swiss-Prot)",
      organism: { taxonId: 9606 },
    });
    const second = await checkIdAsync("P04637", "uniprot", {
      how: "remote",
      species: 9606,
    });
    expect(urls).toHaveLength(1);
    expect(first[0]?.valid).toBe(true);
    expect(second[0]?.valid).toBe(true);
  });

  const reduced: Array<[string, string, unknown, unknown]> = [
    [
      "go",
      "GO:0006917",
      {
        page: { totalElements: 1, size: 20 },
        _embedded: {
          terms: [{ is_obsolete: true, term_replaced_by: "GO_0006915", label: "x" }],
        },
      },
      {
        page: { totalElements: 1 },
        _embedded: { terms: [{ is_obsolete: true, term_replaced_by: "GO_0006915" }] },
      },
    ],
    [
      "hgnc",
      "TP53",
      {
        response: { numFound: 1, docs: [{ symbol: "TP53", status: "Approved", x: 1 }] },
      },
      { response: { numFound: 1, docs: [{ symbol: "TP53", status: "Approved" }] } },
    ],
    [
      "refseq",
      "NM_000546.6",
      { header: {}, result: { uids: ["1"], "1": { title: "x" } } },
      { result: { uids: ["1"] } },
    ],
    [
      "clinvar",
      "VCV000012345",
      { esearchresult: { count: "1", idlist: ["12345"] } },
      { esearchresult: { count: "1" } },
    ],
    ["mirbase", "MIMAT0000001", { hitCount: 1, entries: [{}] }, { hitCount: 1 }],
    [
      "opentargets",
      "ENSG00000139618",
      { data: { target: { id: "ENSG00000139618", name: "x" } } },
      { data: { target: { id: "ENSG00000139618" } } },
    ],
    [
      "dbsnp",
      "rs7412",
      { primary_snapshot_data: { a: 1 } },
      { primary_snapshot_data: {} },
    ],
    ["pdb", "4HHB", { struct: { title: "x" } }, null],
  ];

  it.each(reduced)("%s %s", async (source, id, body, kept) => {
    serving({ status: 200, body });
    await checkIdAsync(id, source, { how: "remote" });
    expect(cachedRecord().body).toEqual(kept);
  });
});

describe("retired, withdrawn, and secondary ids (S2, S3, S4)", () => {
  async function twice(id: string, source: string) {
    const first = await checkIdAsync(id, source, { how: "remote" });
    const second = await checkIdAsync(id, source, { how: "remote" });
    return [first[0], second[0]];
  }

  it("a withdrawn rsID is not current and has no successor, also from the cache", async () => {
    const urls = serving({
      status: 200,
      body: { withdrawn_snapshot_data: { withdrawn_time: "2016-06-17T16:22Z" } },
    });
    for (const r of await twice("rs2000023", "dbsnp")) {
      expect(r?.valid).toBe(false);
      expect(r?.suggestion).toBeNull();
    }
    expect(urls).toHaveLength(1);
    expect(cachedRecord().body).toEqual({ withdrawn_snapshot_data: {} });
  });

  it("a mis-cased symbol suggests the approved spelling, also from the cache", async () => {
    const urls = serving({
      status: 200,
      body: {
        response: { numFound: 1, docs: [{ symbol: "BRCA1", status: "Approved" }] },
      },
    });
    for (const r of await twice("brca1", "hgnc")) {
      expect(r?.valid).toBe(false);
      expect(r?.suggestion).toBe("BRCA1");
    }
    expect(urls).toHaveLength(1);
  });

  it("a secondary UniProt accession suggests the primary, also from the cache", async () => {
    const urls = serving({
      status: 200,
      body: {
        primaryAccession: "P04637",
        entryType: "UniProtKB reviewed (Swiss-Prot)",
        organism: { taxonId: 9606 },
      },
    });
    for (const r of await twice("Q15086", "uniprot")) {
      expect(r?.valid).toBe(false);
      expect(r?.suggestion).toBe("P04637");
    }
    expect(urls).toHaveLength(1);
  });

  it("a UniProt body with no primaryAccession keeps the old verdict", async () => {
    serving({ status: 200, body: { entryType: "UniProtKB reviewed (Swiss-Prot)" } });
    const [r] = await checkIdAsync("Q15086", "uniprot", { how: "remote" });
    expect(r?.valid).toBe(true);
  });
});

describe("cache file names cannot collide (S5)", () => {
  it("matches the shared test vectors", () => {
    expect(remoteCacheName("NM_004006.2:c.100+5del")).toBe(
      "NM_004006.2_c.100_5del-4f79262069da.json",
    );
    expect(remoteCacheName("NM_004006.2:c.100_5del")).toBe(
      "NM_004006.2_c.100_5del-2f6e901ca3aa.json",
    );
    expect(remoteCacheName("tp53")).toBe("tp53-24b641060fac.json");
    expect(remoteCacheName("TP53")).toBe("TP53-ec0901093fd9.json");
    expect(remoteCacheName("MONDO:0005148")).toBe("MONDO_0005148-aeb19c0614d9.json");
  });

  it("looks up two HGVS ids that share a safe form separately", async () => {
    const ids = ["NM_004006.2:c.100+5del", "NM_004006.2:c.100_5del"];
    const urls = serving((url) =>
      url.includes("%2B") ? { status: 422, body: null } : { status: 200, body: null },
    );
    const first = await checkIdAsync(ids, "hgvs", { how: "remote" });
    const second = await checkIdAsync(ids, "hgvs", { how: "remote" });
    expect(first.map((r) => r.valid)).toEqual([false, true]);
    expect(second.map((r) => r.valid)).toEqual([false, true]);
    expect(urls).toHaveLength(2);
    expect(cachedFiles().map((f) => f.split(/[\\/]/).slice(-3).join("/"))).toEqual(
      expect.arrayContaining([
        "mutalyzer/normalize/NM_004006.2_c.100_5del-4f79262069da.json",
        "mutalyzer/normalize/NM_004006.2_c.100_5del-2f6e901ca3aa.json",
      ]),
    );
  });
});

describe("NCBI parity (J2)", () => {
  it("adds the key, tool, and email to E-utilities URLs and redacts them on disk", async () => {
    process.env.NCBI_API_KEY = "k(1)";
    process.env.NCBI_EMAIL = "a@b.org";
    const urls = serving({ status: 200, body: { result: { uids: ["1"] } } });
    await checkIdAsync("NM_000546.6", "refseq", { how: "remote" });
    expect(urls[0]).toBe(
      "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=nuccore&id=NM_000546.6&retmode=json&api_key=k%281%29&tool=biobouncer&email=a%40b.org",
    );
    const stored = cachedRecord().url;
    expect(stored).toContain("api_key=REDACTED");
    expect(stored).toContain("email=REDACTED");
    expect(stored).not.toContain("k%281%29");
  });

  it("spaces default-transport requests to an NCBI host", async () => {
    const real = globalThis.fetch;
    const times: number[] = [];
    globalThis.fetch = async () => {
      times.push(performance.now());
      return new Response(JSON.stringify({ esearchresult: { count: "1" } }), {
        status: 200,
      });
    };
    try {
      await checkIdAsync(["VCV000000001", "VCV000000002"], "clinvar", {
        how: "remote",
      });
    } finally {
      globalThis.fetch = real;
    }
    expect(times).toHaveLength(2);
    expect((times[1] ?? 0) - (times[0] ?? 0)).toBeGreaterThanOrEqual(300);
  });

  it("does not space requests to other hosts", async () => {
    const real = globalThis.fetch;
    const times: number[] = [];
    globalThis.fetch = async () => {
      times.push(performance.now());
      return new Response(JSON.stringify({ page: { totalElements: 1 } }), {
        status: 200,
      });
    };
    try {
      await checkIdAsync(["MONDO:0005148", "MONDO:0005149"], "mondo", {
        how: "remote",
      });
    } finally {
      globalThis.fetch = real;
    }
    expect((times[1] ?? 0) - (times[0] ?? 0)).toBeLessThan(250);
  });
});

describe("custom transports (J4)", () => {
  function throwing(): () => number {
    let calls = 0;
    setRemoteTransport({
      get: async () => {
        calls++;
        throw new Error("socket hang up");
      },
      post: async () => {
        calls++;
        throw new Error("socket hang up");
      },
    });
    return () => calls;
  }

  it("retries a throwing transport, then reports a RemoteError", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const calls = throwing();
    const run = checkIdAsync(["MONDO:0005148", "MONDO:0005149"], "mondo", {
      how: "remote",
      onError: "indeterminate",
    });
    await vi.runAllTimersAsync();
    const out = await run;
    expect(out.map((r) => r.valid)).toEqual([null, null]);
    expect(out[0]?.error).toContain("socket hang up");
    expect(calls()).toBe(6);

    const raising = checkIdAsync("MONDO:0005148", "mondo", { how: "remote" });
    const caught = raising.catch((e: unknown) => e);
    await vi.runAllTimersAsync();
    expect(await caught).toBeInstanceOf(RemoteError);
  });

  it("parses a body given as a JSON string", async () => {
    serving({ status: 200, body: JSON.stringify({ page: { totalElements: 1 } }) });
    const [r] = await checkIdAsync("GO:0006915", "go", { how: "remote" });
    expect(r?.valid).toBe(true);
  });
});

describe("BIOBOUNCER_REMOTE_TTL (S11)", () => {
  it("warns once for a value that is not a number of seconds and does not expire", async () => {
    const warn = vi.spyOn(process, "emitWarning").mockImplementation(() => {});
    process.env.BIOBOUNCER_REMOTE_TTL = "1h";
    const urls = serving({ status: 200, body: { page: { totalElements: 1 } } });
    try {
      for (let i = 0; i < 3; i++) {
        const [r] = await checkIdAsync("MONDO:0005148", "mondo", { how: "remote" });
        expect(r?.valid).toBe(true);
      }
      expect(urls).toHaveLength(1);
      expect(warn).toHaveBeenCalledTimes(1);
      expect(String(warn.mock.calls[0]?.[0])).toContain('"1h"');
    } finally {
      warn.mockRestore();
    }
  });
});
