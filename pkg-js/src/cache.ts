// Cache mode: offline existence against a bundled or user-cache snapshot. Mirrors
// pkg-py/src/biobouncer/_cache.py. Filesystem access goes through the io seam,
// which the browser build replaces with a filesystem-free stub, so cache mode is
// Node-only. In the browser a cache-mode check throws MissingDependencyError and
// snapshots() lists nothing.

import {
  InvalidVersionError,
  MissingDependencyError,
  MissingSnapshotError,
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
import { matches, suggest } from "./pattern";
import { modesOf, type SourceSpec } from "./registry";

// Snapshots ship beside this module: src/_data/snapshots in dev, dist/_data/snapshots
// in the published build. Empty in the browser, where no snapshots are bundled.
const BUNDLED = bundledSnapshotsDir();

// The snapshot builders the R and Python packages know (their pull()). A source
// whose cache block names none of these has no way to get a snapshot.
const BUILDERS = new Set(["obo", "hgnc_tsv"]);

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

/** Whether R and Python can build a snapshot for this source. */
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

function validateVersion(version: string): void {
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

function retiredFromText(text: string): Map<string, string> {
  const map = new Map<string, string>();
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const fields = line.split("\t");
    const retired = fields[0];
    if (retired === undefined) continue;
    map.set(retired, fields.length > 1 ? (fields[1] ?? "") : "");
  }
  return map;
}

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
    throw new MissingSnapshotError(`no ${source} snapshot for version ${version}`);
  }
  return readParsed(hit, "ids", idsFromText);
}

/** The retired-id -> successor map for a snapshot ("" successor when unknown). */
export function snapshotRetired(source: string, version: string): Map<string, string> {
  const hit = findSnapshot(source, version, ".retired.tsv");
  if (hit === null) return new Map();
  return readParsed(hit, "retired", retiredFromText);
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

/** The version to use when a caller omits one: pinned default, newest version, or sample. */
export function defaultCacheVersion(source: string, spec: SourceSpec): string | null {
  const pinned = spec.default_version;
  if (pinned && hasSnapshot(source, pinned)) return pinned;
  const dated = installedVersions(source).filter((v) => v !== "sample");
  if (dated.length > 0) return dated[dated.length - 1] ?? null;
  if (hasSnapshot(source, "sample")) return "sample";
  return null;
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
const retiredFolded = new WeakMap<Map<string, string>, Map<string, Set<string>>>();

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

/** The successor of every retired key equal to `s` ignoring case, when they agree. */
function retiredIgnoringCase(retired: Map<string, string>, s: string): string | null {
  let folded = retiredFolded.get(retired);
  if (folded === undefined) {
    folded = new Map();
    for (const [old, successor] of retired) {
      const key = old.toLowerCase();
      const set = folded.get(key);
      if (set) set.add(successor);
      else folded.set(key, new Set([successor]));
    }
    retiredFolded.set(retired, folded);
  }
  const successors = folded.get(s.toLowerCase());
  if (successors === undefined || successors.size !== 1) return null;
  const [only] = successors;
  return only ? only : null;
}

export interface CacheVerdict {
  valid: boolean;
  normalized: string | null;
  suggestion: string | null;
}

/**
 * The cache-mode verdict for a single input. An input that is not in the id set
 * gets the first suggestion that applies: its own successor when it is retired;
 * the pattern repair when that is in the id set, or the repair's successor when
 * the repair is retired; for a case-insensitive source, the one successor of the
 * retired keys equal to it ignoring case; then the nearest id by edit distance.
 */
export function cacheCheck(
  spec: SourceSpec,
  s: string,
  ids: Set<string>,
  retired: Map<string, string>,
  fuzzy: FuzzyConfig | null,
): CacheVerdict {
  const wellFormed = matches(spec.pattern, s);
  if (wellFormed && ids.has(s)) return { valid: true, normalized: s, suggestion: null };
  const invalid = (suggestion: string | null): CacheVerdict => ({
    valid: false,
    normalized: null,
    suggestion,
  });

  const own = retired.get(s);
  if (own !== undefined) return invalid(own || null);

  if (!wellFormed) {
    const repaired = suggest(spec, s);
    if (repaired !== null) {
      if (ids.has(repaired)) return invalid(repaired);
      const successor = retired.get(repaired);
      if (successor !== undefined) return invalid(successor || null);
    }
  }

  if (spec.suggest?.case_insensitive) {
    const successor = retiredIgnoringCase(retired, s);
    if (successor !== null) return invalid(successor);
  }

  if (fuzzy === null) return invalid(null);
  return invalid(fuzzySuggest(s, indexFor(fuzzy), fuzzy.maxDistance, fuzzy.ignoreCase));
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
