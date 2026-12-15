// Validate and report on a whole column. Mirrors pkg-py/src/biobouncer/report.py.
// report() classifies the column; Report.repair() substitutes the fixable values.

import { type CheckOptions, checkAsync, checkSync, type IdValue } from "./core";
import {
  isRepairable,
  type Reason,
  type Result,
  type SuggestionKind,
  type Summary,
  summarize,
} from "./schema";

export type ReportSummary = Summary;

/** A per-row view of a result: the varying columns, without the report-level constants. */
export interface ReportRow {
  input: string | null;
  valid: boolean | null;
  normalized: string | null;
  suggestion: string | null;
  suggestionKind: SuggestionKind | null;
  reason: Reason | null;
  error: string | null;
}

/** Options for {@link Report.repair}. */
export interface RepairOptions {
  /**
   * Also apply "nearest" suggestions, the edit-distance guesses. Off by default,
   * so a guess such as BRCA3 to BRCA1 never changes data unless asked for.
   */
  fuzzy?: boolean;
}

/**
 * The outcome of checking a whole column. `how` is the mode that answered:
 * "pattern", "cache", or "remote". A report run in existence mode records the
 * mode existence mode used.
 */
export class Report {
  readonly results: Result[];
  readonly sourceDb: string;
  readonly how: string;

  constructor(results: Result[], sourceDb: string, how: string) {
    this.results = results;
    this.sourceDb = sourceDb;
    this.how = how;
  }

  get length(): number {
    return this.results.length;
  }

  get summary(): ReportSummary {
    return summarize(this.results);
  }

  /**
   * The per-row table: input, valid, normalized, suggestion, suggestionKind,
   * reason (why an invalid value is invalid, see {@link Result}), and error (why
   * a remote check was left indeterminate, else null).
   */
  toRows(): ReportRow[] {
    return this.results.map((r) => ({
      input: r.input,
      valid: r.valid,
      normalized: r.normalized,
      suggestion: r.suggestion,
      suggestionKind: r.suggestionKind,
      reason: r.reason,
      error: r.error,
    }));
  }

  /**
   * The column with every fixable value substituted. An invalid value is
   * replaced by its suggestion when the suggestion kind is "format", "replaced",
   * or "alias". A "nearest" suggestion is an edit-distance guess, so it is
   * applied only with `{ fuzzy: true }`. Valid values, invalid values with no
   * suggestion, and missing values stay as they were, so the result has the
   * input's length and order.
   */
  repair(opts: RepairOptions = {}): Array<string | null> {
    const fuzzy = opts.fuzzy ?? false;
    return this.results.map((r) => (isRepairable(r, fuzzy) ? r.suggestion : r.input));
  }

  toString(): string {
    const s = this.summary;
    const unmappable = s.invalid - s.repairable;
    let parts = `${s.valid} valid, ${s.repairable} repairable, ${unmappable} invalid, ${s.missing} missing`;
    if (s.indeterminate > 0) parts += `, ${s.indeterminate} indeterminate`;
    return `<biobouncer report on '${this.sourceDb}' (${this.how} mode): ${parts} of ${s.total}>`;
  }
}

/** Validate a column (an array) and return a Report (offline modes). */
export function report(
  column: readonly IdValue[],
  sourceDb: string,
  opts: CheckOptions = {},
): Report {
  const { results, mode } = checkSync(column, sourceDb, opts);
  return new Report(results, sourceDb, mode);
}

/** Validate a column (an array) and return a Report, in any mode including remote. */
export async function reportAsync(
  column: readonly IdValue[],
  sourceDb: string,
  opts: CheckOptions = {},
): Promise<Report> {
  const { results, mode } = await checkAsync(column, sourceDb, opts);
  return new Report(results, sourceDb, mode);
}
