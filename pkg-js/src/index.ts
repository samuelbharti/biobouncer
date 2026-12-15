// Public entry point for the biobouncer JavaScript/TypeScript package.
//
// The API mirrors the R and Python packages and returns the same verdicts,
// enforced by the shared conformance corpus. Names are idiomatic camelCase in
// memory; serialized output uses the shared snake_case schema so result data is
// identical across languages.

// A named import so the bundler pulls in only the version, not all of package.json.
import { version as pkgVersion } from "../package.json";

/** The installed package version. */
export const version: string = pkgVersion;

export type {
  IdSchemaOptions,
  StandardResult,
  StandardSchemaV1,
} from "./adapters/standard-schema";
export { idSchema } from "./adapters/standard-schema";

export type { SnapshotRow } from "./cache";
export { cacheDir, snapshots } from "./cache";
export type { CheckOptions, IdInput, IdValue } from "./core";
export { checkId, checkIdAsync, isValidId, isValidIdAsync } from "./core";
export * from "./errors";
export type { PullOptions } from "./pull";
export { pull } from "./pull";
export type { SourceInfo, SourceSpec, SpeciesEntry } from "./registry";
export { sourceInfo, sources } from "./registry";
export type { RemoteResponse, RemoteTransport } from "./remote";
export { resetRemoteTransport, setRemoteTransport } from "./remote";
export type { RepairOptions, ReportRow, ReportSummary } from "./report";
export { Report, report, reportAsync } from "./report";
export type {
  Mode,
  Payload,
  Reason,
  Result,
  ResultDict,
  SuggestionKind,
  Summary,
} from "./schema";
export {
  payload,
  RESULT_FIELDS,
  resultDict,
  SCHEMA_VERSION,
  SUMMARY_FIELDS,
} from "./schema";
export type { SynthCategory, SynthOptions, SynthRow } from "./synthesize";
export { synthesize } from "./synthesize";
