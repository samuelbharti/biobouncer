// Cache mode: offline existence against a bundled or user-cache snapshot. Mirrors
// pkg-py/src/biobouncer/_cache.py. Filesystem access goes through the io seam,
// which the browser build replaces with a filesystem-free stub, so cache mode is
// Node-only. In the browser a cache-mode check throws MissingDependencyError and
// snapshots() lists nothing.

import {
  InvalidVersionError,
  MissingDependencyError,
  MissingSnapshotError,
  MissingVersionError,
} from "./errors";
import { compareCodePoints, type FuzzyIndex, fuzzyIndex, fuzzySuggest } from "./fuzzy";
import {
  bundledSnapshotsDir,
  cacheBaseDir,
  existsSync,
  fileStamp,
  HAS_FS,
  isDirectory,
  join,
  readdir,
  readText,
} from "./io";
import {
  ALIAS,
  baseId,
  canonicalForm,
  FORMAT,
  invalid,
  MALFORMED,
  malformedReason,
  NEAREST,
  NOT_CURRENT,
  NOT_FOUND,
  REPLACED,
  type Reason,
  suggest,
  trim,
  type Verdict,
  validVerdict,
} from "./pattern";
import { getSource, modesOf, type SourceSpec } from "./registry";

// Snapshots ship beside this module: src/_data/snapshots in dev, dist/_data/snapshots
// in the published build. Empty in the browser, where no snapshots are bundled.
const BUNDLED = bundledSnapshotsDir();

// The snapshot builders pull() knows, the same set as in R and Python. A source
// whose cache block names none of these has no way to get a snapshot.
export const BUILDERS = new Set(["obo", "hgnc_tsv"]);

/** The snapshot cache directory: BIOBOUNCER_CACHE_DIR, else the platform default. */
export function cacheDir(): string {
  return cacheBaseDir();
}

/** Throw MissingDependencyError when there is no filesystem (the browser build). */
export function requireFilesystem(): void {
  if (!HAS_FS) {
    throw new MissingDependencyError(
      "cache mode needs a filesystem and is not available in the browser; use pattern or remote mode",
    );
  }
}

/** Whether pull() can build a snapshot for this source. */
export function hasBuilder(spec: SourceSpec): boolean {
  const builder = spec.cache?.builder;
  return typeof builder === "string" && BUILDERS.has(builder);
}

/** The message for cache mode on a source that has no snapshot and no builder. */
export function cacheUnavailableMessage(spec: SourceSpec): string {
  const modes = modesOf(spec).filter((m) => m !== "cache");
  return (
    `cache mode is not available for ${spec.key}: no snapshot is installed and ` +
    `the source has no snapshot builder. Supported modes: ${modes.join(", ")}.`
  );
}

/** Throw InvalidVersionError for a version that could leave the snapshot folder. */
export function validateVersion(version: string): void {
  if (
    version === "" ||
    version.includes("/") ||
    version.includes("\\") ||
    version.includes("..")
  ) {
    throw new InvalidVersionError(`invalid version: ${version}`);
  }
}

interface SnapshotHit {
  path: string;
  gz: boolean;
}

function findSnapshot(
  source: string,
  version: string,
  suffix: string,
): SnapshotHit | null {
  validateVersion(version);
  const dirs = [cacheDir(), BUNDLED];
  for (const dir of dirs) {
    const plain = join(dir, source, `${version}${suffix}`);
    if (existsSync(plain)) return { path: plain, gz: false };
    const gz = `${plain}.gz`;
    if (existsSync(gz)) return { path: gz, gz: true };
  }
  return null;
}

// Parsed snapshot files, keyed by kind and path. An entry is reused while the
// file keeps its modification time and size, so repeat calls skip the read, the
// gunzip, and the parse.
const parsed = new Map<string, { stamp: string; value: unknown }>();

function readParsed<T>(hit: SnapshotHit, kind: string, parse: (text: string) => T): T {
  const key = `${kind}\u0000${hit.path}`;
  const stamp = fileStamp(hit.path);
  const memo = parsed.get(key);
  if (memo !== undefined && stamp !== null && memo.stamp === stamp) {
    return memo.value as T;
  }
  const value = parse(readText(hit.path, hit.gz));
  if (stamp !== null) parsed.set(key, { stamp, value });
  return value;
}

function idsFromText(text: string): Set<string> {
  const out = new Set<string>();
  for (const line of text.split(/\r?\n/)) {
    const t = line.trim();
    if (t) out.add(t);
  }
  return out;
}

/**
 * A parsed retired-map sidecar: each retired id and its successor ("" when it
 * has none), and the retired ids whose third field is `alias`. Any other line is
 * a replaced id.
 */
export interface RetiredMap {
  map: Map<string, string>;
  aliases: Set<string>;
}

function retiredFromText(text: string): RetiredMap {
  const map = new Map<string, string>();
  const aliases = new Set<string>();
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const fields = line.split("\t");
    const retired = fields[0];
    if (retired === undefined) continue;
    map.set(retired, fields.length > 1 ? (fields[1] ?? "") : "");
    if (fields.length > 2 && fields[2]?.trim() === ALIAS) aliases.add(retired);
  }
  return { map, aliases };
}

const NO_RETIRED: RetiredMap = { map: new Map(), aliases: new Set() };

/** Whether a `.txt` snapshot for `source`/`version` is installed. */
export function hasSnapshot(source: string, version: string): boolean {
  return findSnapshot(source, version, ".txt") !== null;
}

/**
 * The set of canonical ids in a snapshot, or throw MissingSnapshotError. The set
 * is shared between calls, so callers treat it as read-only.
 */
export function snapshotSet(source: string, version: string): Set<string> {
  requireFilesystem();
  const hit = findSnapshot(source, version, ".txt");
  if (hit === null) {
    throw new MissingSnapshotError(missingSnapshotMessage(source, version));
  }
  return readParsed(hit, "ids", idsFromText);
}

/** The retired map of a snapshot, with its alias set. Empty when there is no sidecar. */
export function snapshotRetiredMap(source: string, version: string): RetiredMap {
  const hit = findSnapshot(source, version, ".retired.tsv");
  if (hit === null) return NO_RETIRED;
  return readParsed(hit, "retired", retiredFromText);
}

/** The retired-id -> successor map for a snapshot ("" successor when unknown). */
export function snapshotRetired(source: string, version: string): Map<string, string> {
  return snapshotRetiredMap(source, version).map;
}

/** One loaded snapshot: the id set and the retired map. Shared, so read-only. */
export interface Snapshot {
  ids: Set<string>;
  retired: Map<string, string>;
  aliases: Set<string>;
}

/** The snapshot for `source`/`version`, or throw MissingSnapshotError. */
export function requireSnapshot(source: string, version: string): Snapshot {
  const ids = snapshotSet(source, version);
  const { map, aliases } = snapshotRetiredMap(source, version);
  return { ids, retired: map, aliases };
}

const DIGIT_OR_NOT = /[0-9]+|[^0-9]+/g;

/**
 * Compare two versions naturally: split each into digit and non-digit runs and
 * compare run by run, digit runs as numbers, so 3.10.0 is newer than 3.9.0. A
 * digit run sorts before a non-digit run, and a version that runs out first sorts
 * first. Versions that tie (01 and 1) fall back to plain code-point order.
 */
export function compareVersions(a: string, b: string): number {
  const ra = a.match(DIGIT_OR_NOT) ?? [];
  const rb = b.match(DIGIT_OR_NOT) ?? [];
  const n = Math.min(ra.length, rb.length);
  for (let i = 0; i < n; i++) {
    const x = ra[i] ?? "";
    const y = rb[i] ?? "";
    const xd = /^[0-9]/.test(x);
    const yd = /^[0-9]/.test(y);
    if (xd && yd) {
      const bx = BigInt(x);
      const by = BigInt(y);
      if (bx !== by) return bx < by ? -1 : 1;
    } else if (xd !== yd) {
      return xd ? -1 : 1;
    } else {
      const c = compareCodePoints(x, y);
      if (c !== 0) return c;
    }
  }
  if (ra.length !== rb.length) return ra.length < rb.length ? -1 : 1;
  return compareCodePoints(a, b);
}

function versionsIn(dir: string, source: string): string[] {
  const versions = new Set<string>();
  for (const name of readdir(join(dir, source))) {
    const version = stripSnapshotExt(name);
    if (version !== null) versions.add(version);
  }
  return [...versions];
}

/** Installed versions for a source, across the cache dir and bundled snapshots. */
export function installedVersions(source: string): string[] {
  const all = new Set<string>([
    ...versionsIn(cacheDir(), source),
    ...versionsIn(BUNDLED, source),
  ]);
  return [...all].sort(compareVersions);
}

const SAMPLE = "sample";

/**
 * The snapshot version cache and existence modes use when none is given: the
 * source's pinned `default_version` when it is installed, else the newest
 * installed version that is not `sample`, in natural order. The bundled
 * `sample` is never picked here; a caller names it with `version: "sample"`.
 * Null when no other snapshot is installed.
 */
export function defaultCacheVersion(source: string, spec: SourceSpec): string | null {
  const installed = installedVersions(source).filter((v) => v !== SAMPLE);
  if (installed.length === 0) return null;
  const pinned = spec.default_version;
  if (pinned && installed.includes(pinned)) return pinned;
  return installed[installed.length - 1] ?? null;
}

/** Installed versions in code-point order, as the error messages list them. */
function listedVersions(source: string): string[] {
  return installedVersions(source).sort(compareCodePoints);
}

/**
 * The error for cache mode with no version and no snapshot to default to. A
 * source with no snapshot builder and nothing installed gets MissingVersionError
 * saying cache mode is not available. Any other source gets MissingSnapshotError
 * naming pull(), and naming the sample too when it is installed, since the
 * sample is never used without asking.
 */
export function noDefaultSnapshotError(source: string, spec: SourceSpec): Error {
  const installed = installedVersions(source);
  if (!hasBuilder(spec) && installed.length === 0) {
    return new MissingVersionError(cacheUnavailableMessage(spec));
  }
  let message = `No snapshot of '${source}' is installed. Run pull('${source}') to download one`;
  message += installed.includes(SAMPLE)
    ? `, or pass { version: "sample" } to use the small bundled sample.`
    : ".";
  return new MissingSnapshotError(message);
}

/** The message when a named snapshot version is not installed. */
export function missingSnapshotMessage(source: string, version: string): string {
  const spec = getSource(source);
  const available = listedVersions(source);
  if (!hasBuilder(spec)) {
    if (available.length === 0) return cacheUnavailableMessage(spec);
    return (
      `No snapshot for '${source}' version '${version}'. Installed versions: ` +
      `${available.join(", ")}. This source has no snapshot builder, so pull() ` +
      "cannot download one."
    );
  }
  const detail =
    available.length > 0
      ? `Installed versions: ${available.join(", ")}.`
      : "No snapshots are installed for this source.";
  return `No snapshot for '${source}' version '${version}'. ${detail} Run pull('${source}') to download one.`;
}

/** Fuzzy configuration for a batch. The index is built on first use and reused. */
export interface FuzzyConfig {
  ids: Set<string>;
  maxDistance: number;
  ignoreCase: boolean;
}

/** Build the fuzzy config for a source, or null when it declares no fuzzy suggest. */
export function buildFuzzy(spec: SourceSpec, ids: Set<string>): FuzzyConfig | null {
  const s = spec.suggest;
  if (!s) return null;
  if (!s.fuzzy) return null;
  return {
    ids,
    maxDistance: s.fuzzy.max_distance,
    ignoreCase: Boolean(s.case_insensitive),
  };
}

// Fuzzy indexes and case-folded retired maps, kept as long as their snapshot.
const fuzzyIndexes = new WeakMap<Set<string>, Map<boolean, FuzzyIndex>>();
const retiredFolded = new WeakMap<Map<string, string>, Map<string, string[]>>();

function indexFor(fuzzy: FuzzyConfig): FuzzyIndex {
  let byCase = fuzzyIndexes.get(fuzzy.ids);
  if (byCase === undefined) {
    byCase = new Map();
    fuzzyIndexes.set(fuzzy.ids, byCase);
  }
  let index = byCase.get(fuzzy.ignoreCase);
  if (index === undefined) {
    index = fuzzyIndex(fuzzy.ids, fuzzy.ignoreCase);
    byCase.set(fuzzy.ignoreCase, index);
  }
  return index;
}

/**
 * The suggestion from every retired key equal to `s` ignoring case, when they
 * all point to one successor. The kind is "alias" when every such key is an
 * alias, else "replaced". Null when no key matches, the keys disagree, or the
 * one successor is empty.
 */
function retiredIgnoringCase(
  snapshot: Snapshot,
  s: string,
  reason: Reason,
): Verdict | null {
  const { retired, aliases } = snapshot;
  let folded = retiredFolded.get(retired);
  if (folded === undefined) {
    folded = new Map();
    for (const old of retired.keys()) {
      const key = old.toLowerCase();
      const spellings = folded.get(key);
      if (spellings) spellings.push(old);
      else folded.set(key, [old]);
    }
    retiredFolded.set(retired, folded);
  }
  const spellings = folded.get(s.toLowerCase());
  if (spellings === undefined) return null;
  const successors = new Set(spellings.map((old) => retired.get(old) ?? ""));
  if (successors.size !== 1) return null;
  const [only] = successors;
  if (!only) return null;
  const kind = spellings.every((old) => aliases.has(old)) ? ALIAS : REPLACED;
  return invalid(reason, only, kind);
}

/** The verdict for a retired id: its successor and kind, or no suggestion. */
function retiredVerdict(snapshot: Snapshot, old: string, reason: Reason): Verdict {
  const successor = snapshot.retired.get(old) ?? "";
  return invalid(reason, successor, snapshot.aliases.has(old) ? ALIAS : REPLACED);
}

/**
 * The edit-distance suggestion, when the source configures `suggest.fuzzy`. A
 * suggestion that equals the input ignoring case is a case fix, so its kind is
 * "format"; any other is "nearest". `reason` is the input's shape reason for a
 * malformed input and "not_found" for a well-formed one. A case fix of a
 * well-formed input makes it "malformed", which outranks "not_found".
 */
function fuzzyFallback(s: string, fuzzy: FuzzyConfig | null, reason: Reason): Verdict {
  if (fuzzy === null) return invalid(reason);
  const guess = fuzzySuggest(s, indexFor(fuzzy), fuzzy.maxDistance, fuzzy.ignoreCase);
  if (guess === null) return invalid(reason);
  if (guess.toLowerCase() === s.toLowerCase()) {
    return invalid(reason === NOT_FOUND ? MALFORMED : reason, guess, FORMAT);
  }
  return invalid(reason, guess, NEAREST);
}

/**
 * The cache-mode verdict for one input. An input with leading or trailing
 * whitespace is invalid; the trimmed value is checked, and its normalized form
 * (when valid) or its suggestion becomes the suggestion. A well-formed id whose
 * base id is in the snapshot is valid. Any other input is invalid, and its
 * suggestion is the first of these that applies:
 *
 * 1. The input (its base id when well-formed) is in the retired map: its
 *    successor, kind "replaced" or "alias", or no suggestion when the map gives
 *    no successor.
 * 2. The input is malformed and has a format repair. A repair in the snapshot is
 *    the suggestion, kind "format"; a repair in the retired map gives its
 *    successor and that entry's kind (or no suggestion).
 * 3. The source sets `suggest.case_insensitive`: the retired keys equal to the
 *    input ignoring case, when they all point to one successor.
 * 4. Fuzzy matching, when the source configures `suggest.fuzzy`.
 *
 * The reason of an input with whitespace, or one that fails the pattern, is
 * "wrong_prefix" or "malformed" whatever the suggestion. A well-formed input is
 * "not_current" when rule 1 or 3 matches, "malformed" when its only suggestion
 * is a case fix (rule 4, kind "format"), and "not_found" otherwise, with or
 * without a "nearest" guess.
 */
export function cacheCheck(
  spec: SourceSpec,
  s: string,
  snapshot: Snapshot,
  fuzzy: FuzzyConfig | null,
): Verdict {
  const trimmed = trim(s);
  // A blank value has nothing to repair. Fuzzy matching would otherwise offer
  // any symbol within the edit distance of the empty string.
  if (trimmed === "") return invalid(malformedReason(spec, s));
  if (trimmed !== s) {
    const inner = cacheCheck(spec, trimmed, snapshot, fuzzy);
    const reason = malformedReason(spec, s);
    if (inner.valid) return invalid(reason, inner.normalized, FORMAT);
    return invalid(reason, inner.suggestion, inner.suggestionKind);
  }
  const canonical = canonicalForm(spec, s);
  const { ids, retired } = snapshot;
  let key: string;
  let repair: string | null = null;
  // The shape reason of an input that is not well formed; null for one that is.
  let shape: Reason | null = null;
  if (canonical !== null) {
    key = baseId(spec, canonical);
    if (ids.has(key)) return validVerdict(canonical);
  } else {
    key = s;
    repair = suggest(spec, s);
    shape = malformedReason(spec, s);
  }
  if (retired.has(key)) return retiredVerdict(snapshot, key, shape ?? NOT_CURRENT);
  if (repair !== null) {
    // Only an input that is not well formed has a repair, so `shape` is set.
    const reason = shape ?? MALFORMED;
    const repairKey = baseId(spec, repair);
    if (ids.has(repairKey)) return invalid(reason, repair, FORMAT);
    if (retired.has(repairKey)) return retiredVerdict(snapshot, repairKey, reason);
  }
  if (spec.suggest?.case_insensitive) {
    const folded = retiredIgnoringCase(snapshot, key, shape ?? NOT_CURRENT);
    if (folded !== null) return folded;
  }
  return fuzzyFallback(key, fuzzy, shape ?? NOT_FOUND);
}

export interface SnapshotRow {
  source: string;
  version: string;
  nIds: number;
  location: "cache" | "bundled";
}

/** The version for an id-snapshot file name, or null when it is not one. */
function stripSnapshotExt(name: string): string | null {
  if (name.endsWith(".txt.gz")) return name.slice(0, -".txt.gz".length);
  if (name.endsWith(".txt")) return name.slice(0, -".txt".length);
  return null;
}

/**
 * Every installed snapshot, from the cache dir and the bundled set, sorted by
 * source and file name. Each row counts the ids in its own file, so a cache-dir
 * copy and a bundled copy of one version are listed separately with their own
 * counts. Anything in the cache dir that is not a source folder is skipped.
 */
export function snapshots(): SnapshotRow[] {
  const rows: SnapshotRow[] = [];
  const scan = (dir: string, location: "cache" | "bundled"): void => {
    for (const source of [...readdir(dir)].sort(compareCodePoints)) {
      const sourceDir = join(dir, source);
      if (!isDirectory(sourceDir)) continue;
      for (const name of [...readdir(sourceDir)].sort(compareCodePoints)) {
        const version = stripSnapshotExt(name);
        if (version === null) continue;
        const path = join(sourceDir, name);
        if (isDirectory(path)) continue;
        const hit = { path, gz: name.endsWith(".gz") };
        rows.push({
          source,
          version,
          nIds: readParsed(hit, "ids", idsFromText).size,
          location,
        });
      }
    }
  };
  scan(cacheDir(), "cache");
  scan(BUNDLED, "bundled");
  return rows;
}
