// A Standard Schema (https://standardschema.dev) adapter, so a biobouncer id
// check plugs into Zod, Valibot, ArkType, and anything else that speaks the spec.
// It delegates to checkId (pattern and cache modes, synchronous) or checkIdAsync
// (remote and existence modes) and follows the missing-passes rule: a null or
// undefined value is not a failure.

import { checkId, checkIdAsync } from "../core";
import { InvalidModeError, InvalidOnError } from "../errors";
import { getSource } from "../registry";
import { failureMessage, type Mode, type Result } from "../schema";
import { resolveSpecies } from "../species";

/** The subset of the Standard Schema v1 interface this adapter implements. */
export interface StandardSchemaV1<Input = string, Output = Input> {
  readonly "~standard": {
    readonly version: 1;
    readonly vendor: string;
    readonly validate: (
      value: unknown,
    ) => StandardResult<Output> | Promise<StandardResult<Output>>;
    readonly types?: { readonly input: Input; readonly output: Output };
  };
}

/** The outcome of a Standard Schema validate call: a value, or a list of issues. */
export type StandardResult<T> =
  | { readonly value: T; readonly issues?: undefined }
  | { readonly issues: ReadonlyArray<{ readonly message: string }> };

/** Options for {@link idSchema}, the same as the check functions take. */
export interface IdSchemaOptions {
  /**
   * The checking mode, as in checkId. "pattern" (the default) and "cache"
   * validate synchronously; "remote" and "existence" return a Promise.
   */
  how?: Mode;
  /** A species name, common name, or taxon id, as in checkId. */
  species?: string | number | null;
  /** The snapshot version for cache and existence modes, as in checkId. */
  version?: string | null;
  /**
   * How a per-id remote failure is handled. Under "indeterminate", an id whose
   * remote check could not complete fails with a "could not be checked" issue,
   * so an unchecked value never passes.
   */
  onError?: "raise" | "indeterminate";
  /** In remote checks, skip any cached response and refetch. */
  refresh?: boolean;
}

const KNOWN_MODES = new Set<string>(["pattern", "cache", "remote", "existence"]);
const SYNC_MODES = new Set<string>(["pattern", "cache"]);

function outcome(value: string, result: Result | undefined): StandardResult<string> {
  const message = result === undefined ? null : failureMessage(result);
  if (message === null) return { value };
  return { issues: [{ message }] };
}

/**
 * A Standard Schema that accepts a valid identifier for `sourceDb`.
 *
 * The source, the mode, `onError`, and the species are checked when the schema is
 * built, so an unknown source or species throws at once, not on the first value.
 * In "pattern" and "cache" modes `validate` returns its result synchronously, so
 * a library's synchronous parse works; "remote" and "existence" return a Promise.
 *
 * A null or undefined value passes (missing is not a failure); any other
 * non-string fails. An invalid id fails with a message that names the suggestion
 * when there is one: `'MLL' is not a valid hgnc id; did you mean KMT2A?`. Under
 * `onError: "indeterminate"`, an id whose remote check could not complete fails
 * with `'X' could not be checked against <source>: <reason>`.
 */
export function idSchema(
  sourceDb: string,
  opts: IdSchemaOptions = {},
): StandardSchemaV1<string> {
  const spec = getSource(sourceDb);
  const how = opts.how ?? "pattern";
  if (typeof how !== "string" || !KNOWN_MODES.has(how)) {
    throw new InvalidModeError(`unknown mode: ${String(how)}`);
  }
  const onError = opts.onError ?? "raise";
  if (onError !== "raise" && onError !== "indeterminate") {
    throw new InvalidOnError(`invalid onError: ${String(onError)}`);
  }
  // Resolved once here, so an unknown species throws when the schema is built
  // and a species given to a source without species warns once, not on every
  // value.
  const species = resolveSpecies(spec, opts.species);
  const checkOpts = {
    how,
    species,
    version: opts.version ?? null,
    onError,
    refresh: opts.refresh ?? false,
  };

  const validate = SYNC_MODES.has(how)
    ? (value: unknown): StandardResult<string> => {
        if (value === null || value === undefined) {
          // Missing is not a failure; pass the value through unchanged.
          return { value: value as unknown as string };
        }
        if (typeof value !== "string") {
          return { issues: [{ message: "expected a string identifier" }] };
        }
        return outcome(value, checkId(value, sourceDb, checkOpts)[0]);
      }
    : async (value: unknown): Promise<StandardResult<string>> => {
        if (value === null || value === undefined) {
          return { value: value as unknown as string };
        }
        if (typeof value !== "string") {
          return { issues: [{ message: "expected a string identifier" }] };
        }
        return outcome(value, (await checkIdAsync(value, sourceDb, checkOpts))[0]);
      };

  return {
    "~standard": {
      version: 1,
      vendor: "biobouncer",
      validate,
    },
  };
}
