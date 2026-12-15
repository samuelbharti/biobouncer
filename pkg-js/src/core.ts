// Dispatch: checkId (sync, offline) and checkIdAsync (all modes). Ported from
// pkg-py/src/biobouncer/core.py. Network I/O is async in JS, so remote mode is
// only available through the async entry points.

import {
  buildFuzzy,
  cacheCheck,
  cacheUnavailableMessage,
  defaultCacheVersion,
  type FuzzyConfig,
  hasBuilder,
  hasSnapshot,
  requireFilesystem,
  snapshotRetired,
  snapshotSet,
} from "./cache";
import {
  BiobouncerError,
  InvalidModeError,
  InvalidOnError,
  MissingSnapshotError,
  MissingVersionError,
} from "./errors";
import { checkOne } from "./pattern";
import { getSource, type SourceSpec } from "./registry";
import { remoteVerdicts, requireResolver, utcStamp } from "./remote";
import type { Mode, Result } from "./schema";

/** One value to check: a string, a finite number, or a missing value (null, undefined, NaN). */
export type IdValue = string | number | bigint | null | undefined;

/** What the check functions take: one value, or an array of values. */
export type IdInput = IdValue | readonly IdValue[];

const KNOWN_MODES = new Set<string>(["pattern", "cache", "remote", "existence"]);
const ON_ERROR = new Set<string>(["raise", "indeterminate"]);

export interface CheckOptions {
  how?: Mode;
  species?: string | number | null;
  version?: string | null;
  refresh?: boolean;
  onError?: "raise" | "indeterminate";
}

type OnError = "raise" | "indeterminate";

interface Prepared {
  how: Mode;
  onError: OnError;
  species: string | number | null;
  spec: SourceSpec;
}

type OfflinePlan =
  | { mode: "pattern" }
  | {
      mode: "cache";
      ids: Set<string>;
      retired: Map<string, string>;
      fuzzy: FuzzyConfig | null;
      version: string;
    };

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

function prepare(sourceDb: string, opts: CheckOptions): Prepared {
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
  return { how, onError, species: opts.species ?? null, spec: getSource(sourceDb) };
}

function planDispatch(
  how: Mode,
  sourceDb: string,
  spec: SourceSpec,
  opts: CheckOptions,
): Plan {
  if (how === "pattern") return { mode: "pattern" };

  if (how === "cache") {
    requireFilesystem();
    const version =
      opts.version != null ? String(opts.version) : defaultCacheVersion(sourceDb, spec);
    if (version === null) {
      if (!hasBuilder(spec))
        throw new MissingVersionError(cacheUnavailableMessage(spec));
      throw new MissingVersionError(`no snapshot version available for ${sourceDb}`);
    }
    if (!hasBuilder(spec) && !hasSnapshot(sourceDb, version)) {
      throw new MissingSnapshotError(cacheUnavailableMessage(spec));
    }
    const ids = snapshotSet(sourceDb, version);
    return {
      mode: "cache",
      ids,
      retired: snapshotRetired(sourceDb, version),
      fuzzy: buildFuzzy(spec, ids),
      version,
    };
  }

  if (how === "existence") {
    // Same as R and Python: a snapshot answers only when the caller names a
    // version. With no version the check goes live, or degrades to pattern.
    if (opts.version != null) {
      const version = String(opts.version);
      if (hasSnapshot(sourceDb, version)) {
        const ids = snapshotSet(sourceDb, version);
        return {
          mode: "cache",
          ids,
          retired: snapshotRetired(sourceDb, version),
          fuzzy: buildFuzzy(spec, ids),
          version,
        };
      }
    }
    if (spec.remote) return { mode: "remote", version: utcStamp() };
    return { mode: "pattern" };
  }

  return { mode: "remote", version: utcStamp() };
}

function assembleOffline(
  items: Array<string | null>,
  plan: OfflinePlan,
  spec: SourceSpec,
  species: string | number | null,
  how: Mode,
  sourceDb: string,
): Result[] {
  const version = plan.mode === "cache" ? plan.version : null;
  // Each distinct input is checked once; repeats reuse its verdict.
  const seen = new Map<
    string,
    { valid: boolean; normalized: string | null; suggestion: string | null }
  >();
  return items.map((s): Result => {
    let valid: boolean | null = null;
    let normalized: string | null = null;
    let suggestion: string | null = null;
    if (s !== null) {
      let v = seen.get(s);
      if (v === undefined) {
        v =
          plan.mode === "cache"
            ? cacheCheck(spec, s, plan.ids, plan.retired, plan.fuzzy)
            : checkOne(spec, s, species);
        seen.set(s, v);
      }
      valid = v.valid;
      normalized = v.normalized;
      suggestion = v.suggestion;
    }
    return {
      input: s,
      valid,
      normalized,
      suggestion,
      sourceDb,
      version,
      species,
      how,
      error: null,
    };
  });
}

/**
 * Validate a scalar or batch offline (pattern, cache, or existence-with-snapshot).
 * A finite number or a bigint is checked as its decimal string, and NaN counts
 * as missing, like null and undefined. Any other value throws a TypeError, as
 * does an iterable that is not an array (a Set, a Map, a generator).
 */
export function checkId(
  x: IdInput,
  sourceDb: string,
  opts: CheckOptions = {},
): Result[] {
  const { how, species, spec } = prepare(sourceDb, opts);
  const plan = planDispatch(how, sourceDb, spec, opts);
  if (plan.mode === "remote") {
    requireResolver(spec);
    throw new BiobouncerError(
      `${how} mode needs the network; use checkIdAsync`,
      "needs_async",
    );
  }
  return assembleOffline(toItems(x), plan, spec, species, how, sourceDb);
}

/** Validate a scalar or batch in any mode, including remote. Input rules as in checkId. */
export async function checkIdAsync(
  x: IdInput,
  sourceDb: string,
  opts: CheckOptions = {},
): Promise<Result[]> {
  const { how, onError, species, spec } = prepare(sourceDb, opts);
  const plan = planDispatch(how, sourceDb, spec, opts);
  const items = toItems(x);
  if (plan.mode !== "remote") {
    return assembleOffline(items, plan, spec, species, how, sourceDb);
  }

  const verdicts = await remoteVerdicts(
    spec,
    items,
    species,
    onError,
    opts.refresh ?? false,
  );
  const out: Result[] = [];
  for (let i = 0; i < items.length; i++) {
    const v = verdicts[i];
    if (v === undefined) throw new Error("verdict length mismatch");
    out.push({
      input: items[i] ?? null,
      valid: v.valid,
      normalized: v.normalized,
      suggestion: v.suggestion,
      sourceDb,
      version: v.fetchedAt ?? plan.version,
      species,
      how,
      error: v.error,
    });
  }
  return out;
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

/** Convenience over checkId: a bare verdict for a scalar, a list for a batch. */
export function isValidId(
  x: IdInput,
  sourceDb: string,
  opts: Omit<CheckOptions, "onError"> = {},
): boolean | null | Array<boolean | null> {
  return scalarize(x, checkId(x, sourceDb, opts));
}

/** Async isValidId supporting every mode, including remote. */
export async function isValidIdAsync(
  x: IdInput,
  sourceDb: string,
  opts: Omit<CheckOptions, "onError"> = {},
): Promise<boolean | null | Array<boolean | null>> {
  return scalarize(x, await checkIdAsync(x, sourceDb, opts));
}
