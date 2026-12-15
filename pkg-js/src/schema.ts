// Result and mode types, shared across every checking mode.
//
// In memory the Result uses idiomatic camelCase field names. Serialized output
// uses the snake_case names in RESULT_FIELDS so the wire format is identical to
// the R and Python packages. The version and field lists come from the vendored
// shared/schema/result.json, as they do in R and Python.

import schema from "./_data/schema/result.json";
import type { Reason, SuggestionKind } from "./pattern";

export type { Reason, SuggestionKind } from "./pattern";

/** A checking mode passed as `how`. */
export type Mode = "pattern" | "cache" | "remote" | "existence";

/** The result-schema version shared across the R, Python, and JS packages. */
export const SCHEMA_VERSION: string = schema.schema_version;

/** Serialized result field names, in schema order (the snake_case wire form). */
export const RESULT_FIELDS: readonly string[] = schema.result_fields;

/** Serialized summary field names, in schema order. */
export const SUMMARY_FIELDS: readonly string[] = schema.summary_fields;

/**
 * The result of checking one input. camelCase in memory; see RESULT_FIELDS for
 * the wire form.
 *
 * - `normalized` is the canonical form when valid. It keeps the form given,
 *   except that a one-letter HGVS protein description is given in three-letter
 *   codes.
 * - `suggestionKind` says where `suggestion` came from, and is null exactly when
 *   `suggestion` is null. See {@link SuggestionKind}.
 * - `reason` says why the input is invalid, and is null when `valid` is not
 *   false. One code per invalid input; when several apply, the first listed
 *   wins. `wrong_prefix`: a CURIE of another source, such as `GO:0006915`
 *   checked against `mondo` (CURIE sources only). `malformed`: not the source's
 *   shape, including surrounding whitespace, an empty value, and anything a
 *   `format` suggestion fixes. `species_mismatch`: a well-formed id of another
 *   species than the one asked for. `not_current`: known to the source but not
 *   a current id (retired, obsolete, merged, secondary, withdrawn, or a
 *   previous or alias symbol). `not_found`: well formed, but absent from the
 *   snapshot or the source; a `nearest` guess keeps this reason. See
 *   {@link Reason}.
 * - `species` is the canonical species name from the source's species map, or
 *   null when no species was given or the source does not check species.
 * - `how` is the mode that answered: "pattern", "cache", or "remote". Existence
 *   mode reports the mode it used, never "existence".
 * - `error` says why the value could not be checked (then `valid` is null),
 *   else null.
 */
export interface Result {
  input: string | null;
  valid: boolean | null;
  normalized: string | null;
  suggestion: string | null;
  suggestionKind: SuggestionKind | null;
  reason: Reason | null;
  sourceDb: string;
  version: string | null;
  species: string | null;
  how: Mode;
  error: string | null;
}

/**
 * Counts over a set of results. `invalid` includes the repairable ones;
 * `repairable` is the subset whose suggestion `Report.repair()` applies by
 * default, so an edit-distance (`nearest`) suggestion is not counted.
 */
export interface Summary {
  total: number;
  valid: number;
  invalid: number;
  repairable: number;
  missing: number;
  indeterminate: number;
}

/**
 * Whether `Report.repair()` replaces this result's input: an invalid result with
 * a suggestion, except that a "nearest" (edit-distance) suggestion needs
 * `fuzzy`.
 */
export function isRepairable(result: Result, fuzzy = false): boolean {
  if (result.valid !== false || result.suggestion === null) return false;
  return fuzzy || result.suggestionKind !== "nearest";
}

/**
 * The adapter message for a result that does not pass, or null if it passes.
 * An invalid id reads `'MLL' is not a valid hgnc id; did you mean KMT2A?`,
 * without the second clause when there is no suggestion. An id whose remote
 * check could not complete reads `'X' could not be checked against <source>:
 * <error>`. R and Python build the same text.
 */
export function failureMessage(result: Result): string | null {
  if (result.valid === false) {
    let message = `'${result.input}' is not a valid ${result.sourceDb} id`;
    if (result.suggestion !== null) message += `; did you mean ${result.suggestion}?`;
    return message;
  }
  if (result.valid === null && result.error !== null) {
    return `'${result.input}' could not be checked against ${result.sourceDb}: ${result.error}`;
  }
  return null;
}

/**
 * Whether an adapter lets this value through: valid, or missing. An invalid
 * value fails, and so does an id whose remote check could not complete.
 */
export function passes(result: Result): boolean {
  return result.valid === true || (result.valid === null && result.error === null);
}

/** Summarize results with the same semantics as the R and Python packages. */
export function summarize(results: Result[]): Summary {
  let valid = 0;
  let invalid = 0;
  let repairable = 0;
  let missing = 0;
  let indeterminate = 0;
  for (const r of results) {
    if (r.valid === true) {
      valid++;
    } else if (r.valid === false) {
      invalid++;
      if (isRepairable(r)) repairable++;
    } else if (r.error !== null) {
      indeterminate++;
    } else {
      missing++;
    }
  }
  return { total: results.length, valid, invalid, repairable, missing, indeterminate };
}

/** One result in the shared wire form: snake_case keys in RESULT_FIELDS order. */
export type ResultDict = {
  input: string | null;
  valid: boolean | null;
  normalized: string | null;
  suggestion: string | null;
  suggestion_kind: SuggestionKind | null;
  reason: Reason | null;
  source_db: string;
  version: string | null;
  species: string | null;
  how: Mode;
  error: string | null;
};

/** A batch in the shared wire form: the schema version, the counts, then each result. */
export interface Payload {
  schema_version: string;
  summary: Summary;
  results: ResultDict[];
}

const WIRE_TO_MEMORY: Record<string, keyof Result> = {
  input: "input",
  valid: "valid",
  normalized: "normalized",
  suggestion: "suggestion",
  suggestion_kind: "suggestionKind",
  reason: "reason",
  source_db: "sourceDb",
  version: "version",
  species: "species",
  how: "how",
  error: "error",
};

/**
 * Serialize one Result to a plain object with the snake_case schema keys in
 * schema order, the same keys and values as Python's biobouncer.schema.result_dict
 * and R's serialized results.
 */
export function resultDict(result: Result): ResultDict {
  const out: Record<string, unknown> = {};
  for (const field of RESULT_FIELDS) {
    const key = WIRE_TO_MEMORY[field];
    out[field] = key === undefined ? null : result[key];
  }
  return out as ResultDict;
}

/**
 * Wrap a batch of results in the versioned envelope
 * {schema_version, summary, results}, as Python's biobouncer.schema.payload does.
 * JSON.stringify(payload(results)) gives the same JSON as the R and Python packages.
 */
export function payload(results: Result[]): Payload {
  const counts = summarize(results);
  const summary: Record<string, number> = {};
  for (const field of SUMMARY_FIELDS) summary[field] = counts[field as keyof Summary];
  return {
    schema_version: SCHEMA_VERSION,
    summary: summary as unknown as Summary,
    results: results.map(resultDict),
  };
}
