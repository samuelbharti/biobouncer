// The shared check for one conformance case, used by the offline and remote
// runners. The case format is described in shared/corpus/README.md.

import { mkdtempSync, readdirSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, vi } from "vitest";
import { checkId, checkIdAsync } from "../src/core";
import { MissingSnapshotError, RemoteError, UnknownSpeciesError } from "../src/errors";
import type { Mode, Result } from "../src/schema";
import { SPECIES_IGNORED_WARNING } from "../src/species";

export interface Case {
  input: string;
  source_db: string;
  how: string;
  species?: string | number | null;
  version?: string | null;
  on_error?: "raise" | "indeterminate";
  offline_only?: boolean;
  expect: {
    valid?: boolean | null;
    normalized?: string;
    suggestion?: string;
    suggestion_kind?: string;
    reason?: string;
    error?: boolean;
    how?: string;
    species?: string | null;
    version?: string;
    raises?: string;
    warning?: string;
  };
  note?: string;
}

// The language-neutral names a case uses for an expected error or warning.
const ERRORS: Record<string, new (...args: never[]) => Error> = {
  unknown_species: UnknownSpeciesError,
  missing_snapshot: MissingSnapshotError,
  remote_error: RemoteError,
};
const WARNINGS: Record<string, string> = { species_ignored: SPECIES_IGNORED_WARNING };

/** Every case in the .jsonl files of `dir`, in file-name order. */
export function loadCases(dir: string): Case[] {
  const cases: Case[] = [];
  for (const f of readdirSync(dir)
    .filter((n) => n.endsWith(".jsonl"))
    .sort()) {
    for (const line of readFileSync(join(dir, f), "utf8").split(/\r?\n/)) {
      const t = line.trim();
      if (t) cases.push(JSON.parse(t) as Case);
    }
  }
  return cases;
}

/**
 * Check one case: the verdict fields, and any optional expectations. Each case
 * gets an empty cache directory, so it sees only the bundled snapshots.
 * `expect.raises` names an error the call throws instead of returning;
 * `expect.warning` a warning it emits exactly once. `how`, `species`, and
 * `version` in `expect` are compared when present; `suggestion_kind` and
 * `reason` always are, and absent means null.
 */
export async function assertCase(c: Case, remote: boolean): Promise<Result | null> {
  process.env.BIOBOUNCER_CACHE_DIR = mkdtempSync(join(tmpdir(), "biobouncer-case-"));
  const opts = {
    how: c.how as Mode,
    species: c.species ?? null,
    version: c.version ?? null,
    onError: c.on_error ?? "raise",
  };
  const run = () =>
    remote
      ? checkIdAsync(c.input, c.source_db, opts)
      : checkId(c.input, c.source_db, opts);
  const warn = vi.spyOn(process, "emitWarning").mockImplementation(() => {});
  try {
    const expected = c.expect;
    if (expected.raises !== undefined) {
      const kind = ERRORS[expected.raises];
      if (kind === undefined) throw new Error(`unknown raises: ${expected.raises}`);
      if (remote) await expect(run()).rejects.toBeInstanceOf(kind);
      else expect(run).toThrow(kind);
      return null;
    }
    const r = (await run())[0];
    if (r === undefined) throw new Error("expected one result");
    const ours = warn.mock.calls
      .map((call) => call[1])
      .filter((type) => Object.values(WARNINGS).includes(String(type)));
    expect(ours).toEqual(
      expected.warning !== undefined ? [WARNINGS[expected.warning]] : [],
    );
    expect(r.valid).toBe(expected.valid ?? null);
    expect(r.normalized).toBe(expected.normalized ?? null);
    expect(r.suggestion).toBe(expected.suggestion ?? null);
    expect(r.suggestionKind).toBe(expected.suggestion_kind ?? null);
    expect(r.reason).toBe(expected.reason ?? null);
    if ("how" in expected) expect(r.how).toBe(expected.how);
    if ("species" in expected) expect(r.species).toBe(expected.species);
    if ("version" in expected) expect(r.version).toBe(expected.version);
    return r;
  } finally {
    warn.mockRestore();
  }
}
