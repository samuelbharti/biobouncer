// Remote conformance: run the shared remote corpus offline against recorded
// fixtures, mirroring pkg-py/tests/test_remote_conformance.py. A GET is keyed by
// URL alone; the Open Targets POST is keyed by (url, ensemblId from the body).
// Each case gets an empty cache directory (see _corpus.ts).

import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, describe, expect, it } from "vitest";
import {
  type RemoteResponse,
  resetRemoteTransport,
  setRemoteTransport,
} from "../src/remote";
import { assertCase, loadCases } from "./_corpus";

const here = dirname(fileURLToPath(import.meta.url));
const dataDir = join(here, "..", "src", "_data");
const corpusDir = join(dataDir, "corpus", "remote");
const fixturesDir = join(dataDir, "fixtures", "remote");

interface Fixture {
  url: string;
  id?: string;
  status: number;
  body: unknown | null;
}

function fixtureKey(url: string, id: string | null): string {
  return `${url}${id ?? ""}`;
}

function buildIndex(): Map<string, Fixture> {
  const index = new Map<string, Fixture>();
  for (const rel of readdirSync(fixturesDir, { recursive: true })) {
    const name = String(rel);
    if (!name.endsWith(".json")) continue;
    const fx = JSON.parse(readFileSync(join(fixturesDir, name), "utf8")) as Fixture;
    index.set(fixtureKey(fx.url, fx.id ?? null), fx);
  }
  return index;
}

const INDEX = buildIndex();

function serve(url: string, id: string | null): RemoteResponse {
  const fx = INDEX.get(fixtureKey(url, id));
  if (fx === undefined)
    throw new Error(`missing fixture for url ${url} id ${String(id)}`);
  return { status: fx.status, body: fx.body };
}

setRemoteTransport({
  get: async (url) => serve(url, null),
  post: async (url, body) => {
    const id = (JSON.parse(body) as { variables: { ensemblId: string } }).variables
      .ensemblId;
    return serve(url, id);
  },
});

afterAll(() => resetRemoteTransport());

const CASES = loadCases(corpusDir);

describe("remote conformance", () => {
  it("the remote corpus is not empty", () => {
    expect(CASES.length).toBeGreaterThan(0);
  });

  // Each case runs in its own `how` (remote, or existence with no installed
  // snapshot) and `onError`. An indeterminate case carries an error; no other
  // case does.
  it.each(CASES)("$source_db $how $input", async (c) => {
    const r = await assertCase(c, true);
    if (r === null) return;
    if (c.expect.error) {
      expect(r.error).not.toBeNull();
    } else {
      expect(r.error).toBeNull();
    }
  });
});
