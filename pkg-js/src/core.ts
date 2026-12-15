// Dispatch: checkId (sync, offline) and checkIdAsync (all modes). Mirrors
// pkg-py/src/biobouncer/core.py. Network I/O is async in JS, so remote mode is
// only available through the async entry points.

import {
  buildFuzzy,
  cacheCheck,
  defaultCacheVersion,
  type FuzzyConfig,
  noDefaultSnapshotError,
  requireFilesystem,
  requireSnapshot,
  type Snapshot,
} from "./cache";
import { BiobouncerError, InvalidModeError, InvalidOnError } from "./errors";
import { checkOne, type Verdict } from "./pattern";
import { getSource, type SourceSpec } from "./registry";
import { remoteVerdicts, requireResolver, utcStamp } from "./remote";
import type { Mode, Result } from "./schema";
import { resolveSpecies } from "./species";

/** One value to check: a string, a finite number, or a missing value (null, undefined, NaN). */
export type IdValue = string | number | bigint | null | undefined;

/** What the check functions take: one value, or an array of values. */
export type IdInput = IdValue | readonly IdValue[];

const KNOWN_MODES = new Set<string>(["pattern", "cache", "remote", "existence"]);
const ON_ERROR = new Set<string>(["raise", "indeterminate"]);

/** Options shared by every check function. */
export interface CheckOptions {
  /**
   * The checking mode. "pattern" (the default) and "cache" run offline;
   * "remote" checks live existence against the source API. "existence" answers
   * from a snapshot when one is installed (the named `version`, else the pinned
   * or newest one that is not `sample`), otherwise checks remotely, and for a
   * source with no resolver checks the pattern. Each result's `how` names the
   * mode that answered, never "existence".
   */
  how?: Mode;
  /**
   * A species for a species-aware source (`ensembl`, `uniprot`): a name such as
   * "mus_musculus", a common name such as "mouse" (either in any case), or an
   * NCBI taxon id as a number or a digit string (10090 or "10090"). Any other
   * value throws UnknownSpeciesError. Each result's `species` is the canonical
   * name. A source without species ignores it: the results carry null and the
   * call emits one SpeciesIgnoredWarning.
   */
  species?: string | number | null;
  /**
   * The snapshot version for cache and existence modes. With none, cache mode
   * uses the source's pinned version, else the newest installed one that is not
   * the bundled `sample`; pass "sample" to use the sample. A named version that
   * is not installed throws MissingSnapshotError in both modes.
   */
  version?: string | null;
  /** In remote checks, skip any cached response and refetch. */
  refresh?: boolean;
  /**
   * How a per-id remote failure is handled: "raise" (the default) throws, and
   * "indeterminate" leaves that id `valid: null` with the failure message in
   * `error`.
   */
  onError?: "raise" | "indeterminate";
}

type OnError = "raise" | "indeterminate";

interface Prepared {
  onError: OnError;
  species: string | null;
  spec: SourceSpec;
  items: Array<string | null>;
  plan: Plan;
}

type OfflinePlan =
  | { mode: "pattern" }
  | { mode: "cache"; snapshot: Snapshot; fuzzy: FuzzyConfig | null; version: string };

type Plan = OfflinePlan | { mode: "remote"; version: string };

function isMissing(v: unknown): boolean {
  return v === null || v === undefined || (typeof v === "number" && Number.isNaN(v));
}

function describe(v: unknown): string {
  if (Array.isArray(v)) return "an array";
  if (typeof v === "object" && v !== null) {
    const name = (v as { constructor?: { name?: unknown } }).constructor?.name;
    return typeof name === "string" && name !== "" && name !== "Object"
      ? `a ${name}`
      : "an object";
  }
  if (typeof v === "number") return String(v);
  return `a ${typeof v}`;
}

/**
 * A finite number as the decimal string Python's str() gives: an integral value
 * with no decimal point or exponent (97490, 1e21 in full), any other value in its
 * shortest round-trip form, with Python's two-digit exponent below 1e-4.
 */
function numberText(n: number): string {
  if (Number.isInteger(n)) return BigInt(n).toString();
  if (Math.abs(n) < 1e-4) {
    return n.toExponential().replace(/e([+-])(\d)$/, (_m, sign, d) => `e${sign}0${d}`);
  }
  return String(n);
}

/** One input value as the string to check, or null when it is missing. */
function coerceItem(v: unknown): string | null {
  if (isMissing(v)) return null;
  if (typeof v === "string") return v;
  if (v instanceof String) return v.valueOf();
  if (typeof v === "number") {
    if (!Number.isFinite(v)) {
      throw new TypeError(
        `cannot check ${String(v)}: expected a string or a finite number`,
      );
    }
    return numberText(v);
  }
  if (typeof v === "bigint") return v.toString();
  throw new TypeError(
    `cannot check ${describe(v)}: each value has to be a string, a finite number, null, or undefined`,
  );
}

/** A string (or String object) or a single value is scalar; only an array is a batch. */
function isScalarInput(x: unknown): boolean {
  return !Array.isArray(x);
}

function toItems(x: unknown): Array<string | null> {
  if (Array.isArray(x)) return Array.from(x, coerceItem);
  if (
    x !== null &&
    typeof x === "object" &&
    !(x instanceof String) &&
    typeof (x as { [Symbol.iterator]?: unknown })[Symbol.iterator] === "function"
  ) {
    throw new TypeError(
      `cannot check ${describe(x)}: pass a single value or an array (convert with Array.from)`,
    );
  }
  return [coerceItem(x)];
}

function cachePlan(sourceDb: string, spec: SourceSpec, version: string): OfflinePlan {
  const snapshot = requireSnapshot(sourceDb, version);
  return { mode: "cache", snapshot, fuzzy: buildFuzzy(spec, snapshot.ids), version };
}

/**
 * The mode that answers and its snapshot. Cache mode uses the named version,
 * else the pinned `default_version` when installed, else the newest installed
 * snapshot that is not `sample`; with none of those it throws. Existence mode
 * answers from the same snapshot when there is one, and throws like cache mode
 * for a named version that is not installed. With no version and no snapshot it
 * checks remotely when the source has a resolver, else by pattern.
 */
function resolveMode(
  how: Mode,
  sourceDb: string,
  spec: SourceSpec,
  version: string | null | undefined,
): Plan {
  if (how === "pattern") return { mode: "pattern" };
  if (how === "remote") return { mode: "remote", version: utcStamp() };
  // A named snapshot, or cache mode at all, needs a filesystem; in the browser
  // this throws MissingDependencyError before any snapshot lookup.
  if (how === "cache" || version != null) requireFilesystem();
  if (version != null) return cachePlan(sourceDb, spec, String(version));
  const fallback = defaultCacheVersion(sourceDb, spec);
  if (fallback !== null) return cachePlan(sourceDb, spec, fallback);
  if (how === "cache") throw noDefaultSnapshotError(sourceDb, spec);
  if (spec.remote) return { mode: "remote", version: utcStamp() };
  return { mode: "pattern" };
}

function prepare(x: unknown, sourceDb: string, opts: CheckOptions): Prepared {
  if (typeof sourceDb !== "string") {
    throw new TypeError("sourceDb has to be a string");
  }
  const how = opts.how ?? "pattern";
  if (typeof how !== "string" || !KNOWN_MODES.has(how)) {
    throw new InvalidModeError(`unknown mode: ${String(how)}`);
  }
  const onError = opts.onError ?? "raise";
  if (!ON_ERROR.has(onError)) {
    throw new InvalidOnError(`invalid onError: ${onError}`);
  }
  const spec = getSource(sourceDb);
  const species = resolveSpecies(spec, opts.species);
  const items = toItems(x);
  const plan = resolveMode(how, sourceDb, spec, opts.version);
  return { onError, species, spec, items, plan };
}

function assembleOffline(
  items: Array<string | null>,
  plan: OfflinePlan,
  spec: SourceSpec,
  species: string | null,
  sourceDb: string,
): Result[] {
  const version = plan.mode === "cache" ? plan.version : null;
  // Each distinct input is checked once; repeats reuse its answer.
  const seen = new Map<string, Verdict>();
  return items.map((s): Result => {
    let v: Verdict | undefined;
    if (s !== null) {
      v = seen.get(s);
      if (v === undefined) {
        v =
          plan.mode === "cache"
            ? cacheCheck(spec, s, plan.snapshot, plan.fuzzy)
            : checkOne(spec, s, species);
        seen.set(s, v);
      }
    }
    return {
      input: s,
      valid: v ? v.valid : null,
      normalized: v ? v.normalized : null,
      suggestion: v ? v.suggestion : null,
      suggestionKind: v ? v.suggestionKind : null,
      reason: v ? v.reason : null,
      sourceDb,
      version,
      species,
      how: plan.mode,
      error: null,
    };
  });
}

/** checkId, and the mode that answered, which report() records. */
export function checkSync(
  x: unknown,
  sourceDb: string,
  opts: CheckOptions,
): { results: Result[]; mode: Mode } {
  const { species, spec, items, plan } = prepare(x, sourceDb, opts);
  if (plan.mode === "remote") {
    requireResolver(spec);
    throw new BiobouncerError(
      `${opts.how ?? "pattern"} mode needs the network; use checkIdAsync`,
      "needs_async",
    );
  }
  return {
    results: assembleOffline(items, plan, spec, species, sourceDb),
    mode: plan.mode,
  };
}

/** checkIdAsync, and the mode that answered, which reportAsync() records. */
export async function checkAsync(
  x: unknown,
  sourceDb: string,
  opts: CheckOptions,
): Promise<{ results: Result[]; mode: Mode }> {
  const { onError, species, spec, items, plan } = prepare(x, sourceDb, opts);
  if (plan.mode !== "remote") {
    return {
      results: assembleOffline(items, plan, spec, species, sourceDb),
      mode: plan.mode,
    };
  }

  const verdicts = await remoteVerdicts(
    spec,
    items,
    species,
    onError,
    opts.refresh ?? false,
  );
  const results: Result[] = [];
  for (let i = 0; i < items.length; i++) {
    const v = verdicts[i];
    if (v === undefined) throw new Error("result length mismatch");
    results.push({
      input: items[i] ?? null,
      valid: v.valid,
      normalized: v.normalized,
      suggestion: v.suggestion,
      suggestionKind: v.suggestionKind,
      reason: v.reason,
      sourceDb,
      version: v.fetchedAt ?? plan.version,
      species,
      how: "remote",
      error: v.error,
    });
  }
  return { results, mode: "remote" };
}

/**
 * Validate a scalar or batch offline: pattern mode, cache mode, or existence
 * mode when it answers from a snapshot or the pattern. A finite number or a
 * bigint is checked as its decimal string, and NaN counts as missing, like null
 * and undefined. Any other value throws a TypeError, as does an iterable that is
 * not an array (a Set, a Map, a generator). A check that needs the network
 * throws; use checkIdAsync for it.
 *
 * Each invalid result's `reason` says why it failed (see {@link Reason}). It is
 * null for a valid, missing, or indeterminate result. Pattern mode gives only
 * "wrong_prefix", "malformed", and "species_mismatch"; existence mode gives the
 * reason of the mode that answered.
 */
export function checkId(
  x: IdInput,
  sourceDb: string,
  opts: CheckOptions = {},
): Result[] {
  return checkSync(x, sourceDb, opts).results;
}

/** Validate a scalar or batch in any mode, including remote. Input rules as in checkId. */
export async function checkIdAsync(
  x: IdInput,
  sourceDb: string,
  opts: CheckOptions = {},
): Promise<Result[]> {
  return (await checkAsync(x, sourceDb, opts)).results;
}

function scalarize(
  x: unknown,
  results: Result[],
): boolean | null | Array<boolean | null> {
  if (isScalarInput(x)) {
    const first = results[0];
    return first ? first.valid : null;
  }
  return results.map((r) => r.valid);
}

/**
 * Convenience over checkId that returns only the `valid` field: one value for a
 * scalar, a list for a batch. Each value is `true` (valid), `false` (invalid), or
 * `null`: a missing input, or under `onError: "indeterminate"` an id whose remote
 * check could not complete.
 */
export function isValidId(
  x: IdInput,
  sourceDb: string,
  opts: CheckOptions = {},
): boolean | null | Array<boolean | null> {
  return scalarize(x, checkId(x, sourceDb, opts));
}

/** Async isValidId supporting every mode, including remote. Values as in isValidId. */
export async function isValidIdAsync(
  x: IdInput,
  sourceDb: string,
  opts: CheckOptions = {},
): Promise<boolean | null | Array<boolean | null>> {
  return scalarize(x, await checkIdAsync(x, sourceDb, opts));
}
