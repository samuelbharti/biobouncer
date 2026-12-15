// Build a synthetic, labeled column of ids for any source. Mirrors
// pkg-py/src/biobouncer/synthetic.py. Each value is labeled with the verdict
// checkId() gives it, and the column matches synthesize_ids() in R.

import { snapshotRetired, snapshotSet } from "./cache";
import { checkId } from "./core";
import { InvalidModeError } from "./errors";
import { partitionFirst } from "./pattern";
import { getSource, type SourceSpec } from "./registry";
import {
  isRepairable,
  type Mode,
  type Reason,
  type Result,
  type SuggestionKind,
} from "./schema";

/** How the checker classifies a synthesized value. */
export type SynthCategory = "valid" | "repairable" | "invalid" | "missing";

/**
 * One synthesized value with its category and the verdict the checker gave it:
 * `valid`, `normalized`, `suggestion`, `suggestionKind`, and `reason`. A
 * "repairable" row is one `Report.repair()` fixes by default, so a value whose
 * only suggestion is an edit-distance guess (kind "nearest") is "invalid".
 */
export interface SynthRow {
  input: string | null;
  category: SynthCategory;
  valid: boolean | null;
  normalized: string | null;
  suggestion: string | null;
  suggestionKind: SuggestionKind | null;
  reason: Reason | null;
}

type Category = SynthCategory;

const CATEGORIES: Category[] = ["valid", "repairable", "invalid", "missing"];
const BREAKERS = ["!", " x", "##"];
const ABSENT_OFFSET = 9_000_000;

export interface SynthOptions {
  /** "pattern" (the default) or "cache". Generation never touches the network. */
  how?: Mode;
  version?: string | null;
  nValid?: number;
  nRepairable?: number;
  nInvalid?: number;
  missing?: number;
  seed?: number;
}

const DIGIT_RUN = /[0-9]+/g;

/** Return `s` with its last run of digits increased by `delta`, keeping its width. */
function incrementLastDigitRun(s: string, delta: number): string | null {
  const runs = [...s.matchAll(DIGIT_RUN)];
  const run = runs[runs.length - 1];
  if (run === undefined || run.index === undefined) return null;
  const digits = run[0];
  const value = Number.parseInt(digits, 10) + delta;
  if (value < 0) return null;
  const replacement = String(value).padStart(digits.length, "0");
  return s.slice(0, run.index) + replacement + s.slice(run.index + digits.length);
}

function validValues(spec: SourceSpec, n: number, seed: number): string[] {
  const example = spec.example;
  if (!example) return [];
  const values = [example];
  for (let i = 1; i < n; i++) {
    const cand = incrementLastDigitRun(example, i + seed);
    if (cand !== null && !values.includes(cand)) values.push(cand);
  }
  return values;
}

function repairableValues(spec: SourceSpec): string[] {
  const example = spec.example;
  if (!example) return [];
  const candidates: string[] = [];
  if (spec.curie) {
    const [head, sep, local] = partitionFirst(example, ":");
    if (sep && head.toLowerCase() !== head) {
      candidates.push(`${head.toLowerCase()}:${local}`);
    }
    if (spec.curie.pad_to && /^[0-9]+$/.test(local)) {
      const stripped = local.replace(/^0+/, "") || "0";
      if (stripped !== local) candidates.push(`${head}:${stripped}`);
    }
    return candidates;
  }
  const c = spec.normalize?.case;
  if (c === "upper" && example.toLowerCase() !== example) {
    candidates.push(example.toLowerCase());
  } else if (c === "lower" && example.toUpperCase() !== example) {
    candidates.push(example.toUpperCase());
  }
  return candidates;
}

function invalidValues(spec: SourceSpec, n: number): string[] {
  const example = spec.example;
  if (!example) return [];
  return BREAKERS.slice(0, n).map((b) => `${example}${b}`);
}

function wellformedAbsent(spec: SourceSpec): string | null {
  const example = spec.example;
  if (!example) return null;
  return incrementLastDigitRun(example, ABSENT_OFFSET);
}

function categorize(r: Result): Category {
  if (r.valid === true) return "valid";
  if (r.valid === null) return "missing";
  if (isRepairable(r)) return "repairable";
  return "invalid";
}

function labelRow(
  sourceDb: string,
  value: string | null,
  how: Mode,
  version: string | null,
): SynthRow {
  const results = checkId([value], sourceDb, { how, version });
  const r = results[0];
  if (r === undefined) throw new Error("expected one result");
  return {
    input: r.input,
    category: categorize(r),
    valid: r.valid,
    normalized: r.normalized,
    suggestion: r.suggestion,
    suggestionKind: r.suggestionKind,
    reason: r.reason,
  };
}

// Label values in order and keep up to `limit` that land in `target`. The count
// is checked before each value, so a limit of 0 keeps nothing. Repeated ids are
// labeled once; missing values (null) are not deduplicated.
function rowsFor(
  sourceDb: string,
  values: Array<string | null>,
  target: Category,
  limit: number,
  how: Mode,
  version: string | null,
): SynthRow[] {
  const rows: SynthRow[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    if (rows.length >= limit) break;
    if (value !== null) {
      if (seen.has(value)) continue;
      seen.add(value);
    }
    const r = labelRow(sourceDb, value, how, version);
    if (r.category === target) rows.push(r);
  }
  return rows;
}

function count(name: string, value: unknown, fallback: number): number {
  if (value === undefined) return fallback;
  if (typeof value !== "number") {
    throw new TypeError(
      `${name} has to be a non-negative integer, got ${typeof value}`,
    );
  }
  if (!Number.isInteger(value) || value < 0) {
    throw new RangeError(`${name} has to be a non-negative integer, got ${value}`);
  }
  return value;
}

function interleave(buckets: Record<Category, SynthRow[]>): SynthRow[] {
  const ordered = CATEGORIES.map((c) => buckets[c]);
  const depth = Math.max(0, ...ordered.map((b) => b.length));
  const out: SynthRow[] = [];
  for (let i = 0; i < depth; i++) {
    for (const bucket of ordered) {
      const item = bucket[i];
      if (item !== undefined) out.push(item);
    }
  }
  return out;
}

/** Build a synthetic, labeled column of ids for one source. */
export function synthesize(sourceDb: string, opts: SynthOptions = {}): SynthRow[] {
  const how = opts.how ?? "pattern";
  if (how !== "pattern" && how !== "cache") {
    throw new InvalidModeError(
      `synthesize labels ids in "pattern" or "cache" mode, got ${JSON.stringify(how)}`,
    );
  }
  const nValid = count("nValid", opts.nValid, 2);
  const nRepairable = count("nRepairable", opts.nRepairable, 1);
  const nInvalid = count("nInvalid", opts.nInvalid, 1);
  const missing = count("missing", opts.missing, 1);
  const seed = opts.seed ?? 0;
  const spec = getSource(sourceDb);

  let validVals: Array<string | null>;
  let repairableVals: Array<string | null>;
  let invalidVals: Array<string | null>;
  let version: string | null = null;

  if (how === "cache") {
    version = opts.version ?? "sample";
    const ids = [...snapshotSet(sourceDb, version)].sort();
    const retired = [...snapshotRetired(sourceDb, version).keys()].sort();
    validVals = ids.slice(0, nValid);
    repairableVals = [...retired, ...repairableValues(spec)];
    const absent = wellformedAbsent(spec);
    invalidVals = absent !== null ? [absent] : [];
  } else {
    validVals = validValues(spec, nValid, seed);
    repairableVals = repairableValues(spec);
    invalidVals = invalidValues(spec, BREAKERS.length);
  }

  const buckets: Record<Category, SynthRow[]> = {
    valid: rowsFor(sourceDb, validVals, "valid", nValid, how, version),
    repairable: rowsFor(
      sourceDb,
      repairableVals,
      "repairable",
      nRepairable,
      how,
      version,
    ),
    invalid: rowsFor(sourceDb, invalidVals, "invalid", nInvalid, how, version),
    missing: rowsFor(
      sourceDb,
      Array(missing).fill(null),
      "missing",
      missing,
      how,
      version,
    ),
  };
  return interleave(buckets);
}
