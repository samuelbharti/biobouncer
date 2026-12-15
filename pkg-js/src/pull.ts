// pull(): download a full snapshot for cache mode, ported from the builders in
// pkg-py/src/biobouncer/_cache.py. The parsers write byte-identical snapshots to
// the R and Python builders. Disk writes go through the io seam, so the browser
// build compiles; there pull() throws MissingDependencyError.

import { BUILDERS, cacheDir, validateVersion } from "./cache";
import {
  MissingDependencyError,
  MissingVersionError,
  NoBuilderError,
  RemoteError,
} from "./errors";
import { compareCodePoints } from "./fuzzy";
import { HAS_FS, join, writeTextAtomic } from "./io";
import { matches } from "./pattern";
import { getSource, type SourceSpec } from "./registry";

/** Options for {@link pull}. */
export interface PullOptions {
  /**
   * The version to write. An OBO snapshot defaults to the ontology's own
   * `data-version`; an HGNC snapshot defaults to the source's pinned
   * `default_version`, which also picks the dated archive to download.
   */
  version?: string | null;
  /** Print nothing. By default two lines go to standard output. */
  quiet?: boolean;
  /** Seconds to wait for the download. Default 120. */
  timeout?: number;
}

const USER_AGENT = "biobouncer/0.1 (+https://github.com/samuelbharti/biobouncer)";

// Python's str.splitlines() boundaries, so a file splits into the same lines.
// "\r\n" counts as one break.
const LINE_BREAKS = new Set([
  0x0a, 0x0b, 0x0c, 0x0d, 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029,
]);

function splitLines(text: string): string[] {
  const lines: string[] = [];
  let start = 0;
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    if (!LINE_BREAKS.has(code)) continue;
    lines.push(text.slice(start, i));
    if (code === 0x0d && text.charCodeAt(i + 1) === 0x0a) i++;
    start = i + 1;
  }
  if (start < text.length) lines.push(text.slice(start));
  return lines;
}

function sortCodePoints(values: Iterable<string>): string[] {
  return [...values].sort(compareCodePoints);
}

function sanitizeVersion(raw: string): string {
  let v = raw.trim();
  if (v.startsWith("releases/")) v = v.slice("releases/".length);
  return v.replace(/[^A-Za-z0-9._-]/g, "-");
}

/** What a builder extracts: the version it found, the ids, the retired map, and the aliases. */
interface Built {
  version: string | null;
  ids: string[];
  retired: Map<string, string>;
  aliases: string[];
}

interface OboTerm {
  id: string | null;
  obsolete: boolean;
  replacedBy: string[];
  altId: string[];
}

/**
 * Extract the version, current ids, and retired map from OBO text. Only
 * `[Term]` stanzas are read. A term with `is_obsolete: true` is left out of the
 * id set and goes into the retired map with its first `replaced_by` as the
 * successor, or an empty successor when it has none. Each `alt_id` of a current
 * term maps to that term; an `alt_id` of an obsolete term maps to the term's
 * successor and is left out when there is none. Only ids that match `pattern`
 * are kept. An id in the current set is never retired, and when a retired id
 * appears twice the first in file order wins. Ids and retired keys are sorted by
 * code point, as R and Python sort them.
 */
export function parseObo(text: string, pattern: string): Built {
  let version: string | null = null;
  const terms: OboTerm[] = [];
  let term: OboTerm | null = null;
  for (const line of splitLines(text)) {
    if (version === null && line.startsWith("data-version:")) {
      version = sanitizeVersion(line.slice("data-version:".length)) || null;
      continue;
    }
    const stripped = line.trim();
    if (stripped.startsWith("[")) {
      term = null;
      if (stripped === "[Term]") {
        term = { id: null, obsolete: false, replacedBy: [], altId: [] };
        terms.push(term);
      }
      continue;
    }
    if (term === null) continue;
    const cut = stripped.indexOf(":");
    if (cut < 0) continue;
    const tag = stripped.slice(0, cut);
    // A value ends at a " !" comment, as in "is_a: GO:0008150 ! biological_process".
    const value = stripped
      .slice(cut + 1)
      .trim()
      .replace(/\s+!.*$/, "");
    if (tag === "id" && term.id === null) term.id = value;
    else if (tag === "is_obsolete") term.obsolete = value === "true";
    else if (tag === "replaced_by") term.replacedBy.push(value);
    else if (tag === "alt_id") term.altId.push(value);
  }

  const current = new Set<string>();
  for (const t of terms) {
    if (t.id && !t.obsolete && matches(pattern, t.id)) current.add(t.id);
  }
  const retired = new Map<string, string>();
  const retire = (old: string, successor: string): void => {
    if (current.has(old) || retired.has(old) || !matches(pattern, old)) return;
    retired.set(old, successor);
  };
  for (const t of terms) {
    if (!t.id) continue;
    if (t.obsolete) {
      const successor = t.replacedBy[0] ?? "";
      retire(t.id, successor);
      if (successor) for (const alt of t.altId) retire(alt, successor);
    } else if (current.has(t.id)) {
      for (const alt of t.altId) retire(alt, t.id);
    }
  }
  const sorted = new Map(
    sortCodePoints(retired.keys()).map((k) => [k, retired.get(k) ?? ""]),
  );
  return { version, ids: sortCodePoints(current), retired: sorted, aliases: [] };
}

/** Split an HGNC multi-value field on "|", trimming quotes and spaces. */
function splitPipe(field: string): string[] {
  const stripQuotes = (s: string) => s.replace(/^"+|"+$/g, "");
  const whole = stripQuotes(field.trim());
  if (!whole) return [];
  return whole
    .split("|")
    .filter((tok) => tok.trim())
    .map((tok) => stripQuotes(tok.trim()));
}

/**
 * Extract the approved ids, retired map, and aliases from an HGNC complete-set
 * TSV. Columns are found by name. The approved set is every `symbol` whose
 * `status` is `Approved` and matches the pattern. The retired map sends a
 * previous or alias symbol to its approved successor: a previous symbol wins
 * over an alias, a symbol that is itself approved is never retired, and a
 * symbol with two or more approved successors is dropped. `aliases` lists the
 * retired keys that came from `alias_symbol` and are not a previous symbol. The
 * version is always null (the download date names an HGNC snapshot).
 */
export function parseHgncTsv(text: string, pattern: string): Built {
  const lines = splitLines(text);
  const empty: Built = { version: null, ids: [], retired: new Map(), aliases: [] };
  const [headerLine, ...rows] = lines;
  if (headerLine === undefined) return empty;
  const header = headerLine.split("\t");
  const index = new Map(header.map((name, i) => [name, i]));
  const cSymbol = index.get("symbol");
  const cStatus = index.get("status");
  if (cSymbol === undefined || cStatus === undefined) {
    throw new Error("HGNC TSV is missing the 'symbol' or 'status' column.");
  }
  const cPrev = index.get("prev_symbol");
  const cAlias = index.get("alias_symbol");

  const approved = new Set<string>();
  const prevMap = new Map<string, Set<string>>();
  const aliasMap = new Map<string, Set<string>>();
  const add = (map: Map<string, Set<string>>, old: string, symbol: string): void => {
    const set = map.get(old);
    if (set) set.add(symbol);
    else map.set(old, new Set([symbol]));
  };
  for (const line of rows) {
    if (!line.trim()) continue;
    const fields = line.split("\t");
    if (fields.length <= Math.max(cSymbol, cStatus)) continue;
    if ((fields[cStatus] ?? "").trim() !== "Approved") continue;
    const symbol = (fields[cSymbol] ?? "").trim();
    if (!symbol || !matches(pattern, symbol)) continue;
    approved.add(symbol);
    if (cPrev !== undefined && cPrev < fields.length) {
      for (const old of splitPipe(fields[cPrev] ?? "")) add(prevMap, old, symbol);
    }
    if (cAlias !== undefined && cAlias < fields.length) {
      for (const old of splitPipe(fields[cAlias] ?? "")) add(aliasMap, old, symbol);
    }
  }

  const retired = new Map<string, string>();
  const aliases: string[] = [];
  for (const old of sortCodePoints(new Set([...prevMap.keys(), ...aliasMap.keys()]))) {
    if (!old || approved.has(old) || !matches(pattern, old)) continue;
    const prev = prevMap.get(old);
    const targets = prev && prev.size > 0 ? prev : aliasMap.get(old);
    if (targets && targets.size === 1) {
      const [only] = targets;
      retired.set(old, only ?? "");
      if (!prevMap.has(old)) aliases.push(old);
    }
  }
  return { version: null, ids: sortCodePoints(approved), retired, aliases };
}

/**
 * The sidecar lines for a retired map, sorted by retired id. Each line is
 * `retired<TAB>successor`; an alias gets a third field, `alias`.
 */
export function retiredLines(
  retired: Map<string, string>,
  aliases: Iterable<string>,
): string[] {
  const aliasSet = new Set(aliases);
  return sortCodePoints(retired.keys()).map((old) => {
    const succ = retired.get(old) ?? "";
    return aliasSet.has(old) ? `${old}\t${succ}\talias` : `${old}\t${succ}`;
  });
}

interface Builder {
  url(spec: SourceSpec, version: string | null): string;
  build(text: string, spec: SourceSpec): Built;
}

const BUILDER_IMPLS: Record<string, Builder> = {
  obo: {
    url: (spec) => String(spec.cache?.obo_url),
    build: (text, spec) => parseObo(text, spec.pattern),
  },
  hgnc_tsv: {
    url: (spec, version) => {
      const template = String(spec.cache?.tsv_url);
      const resolved = version ?? spec.default_version ?? "";
      return template.includes("{version}")
        ? template.replaceAll("{version}", resolved)
        : template;
    },
    build: (text, spec) => parseHgncTsv(text, spec.pattern),
  },
};

/** Fetch `url` and decode it as UTF-8. A failed request throws RemoteError. */
async function downloadText(url: string, timeout: number): Promise<string> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const res = await fetch(url, {
      headers: { "User-Agent": USER_AGENT },
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new RemoteError(
        `the download from ${url} failed with status ${res.status}`,
      );
    }
    // Invalid bytes become U+FFFD and a byte order mark is kept, as Python's
    // decode("utf-8", errors="replace") does.
    return new TextDecoder("utf-8", { ignoreBOM: true }).decode(
      await res.arrayBuffer(),
    );
  } catch (e) {
    if (e instanceof RemoteError) throw e;
    const detail = e instanceof Error ? e.message : String(e);
    throw new RemoteError(`the download from ${url} failed: ${detail}`);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Download a full snapshot for cache mode into the cache directory, and return
 * the path of the id file it wrote.
 *
 * The source's `cache.builder` decides the download: `obo` fetches the ontology
 * release, `hgnc_tsv` the HGNC complete set. Identifiers that match the source
 * pattern go to `cacheDir()/<source>/<version>.txt`, and a retired-id map, when
 * the builder produces one, to the `<version>.retired.tsv` beside it, with an
 * `alias` third field on each HGNC alias symbol. Both files are written
 * atomically. The files are the ones Python's `pull()` writes, in the same
 * folder by default, so either package reads a snapshot the other pulled.
 *
 * A source with no builder throws NoBuilderError. A failed download, or one that
 * holds no identifiers (an HTML error page, an empty file), throws RemoteError,
 * and then nothing is written, so an empty snapshot never becomes the default
 * version. In the browser build there is no filesystem, so pull() throws
 * MissingDependencyError.
 */
export async function pull(sourceDb: string, opts: PullOptions = {}): Promise<string> {
  if (!HAS_FS) {
    throw new MissingDependencyError(
      "pull() needs a filesystem and is not available in the browser; run it in Node",
    );
  }
  const spec = getSource(sourceDb);
  const requested = opts.version != null ? String(opts.version) : null;
  if (requested !== null) validateVersion(requested);
  const builderName = spec.cache?.builder;
  const builder =
    typeof builderName === "string" && BUILDERS.has(builderName)
      ? BUILDER_IMPLS[builderName]
      : undefined;
  if (builder === undefined) {
    throw new NoBuilderError(`No snapshot builder is available for '${sourceDb}'.`);
  }
  const quiet = opts.quiet ?? false;
  const url = builder.url(spec, requested);
  if (!quiet) console.log(`Downloading ${url} ...`);
  const text = await downloadText(url, opts.timeout ?? 120);
  const built = builder.build(text, spec);
  if (built.ids.length === 0) {
    throw new RemoteError(
      `the download from ${url} held no identifiers for '${sourceDb}', so no snapshot was written`,
    );
  }
  const version = requested ?? built.version ?? spec.default_version ?? null;
  if (!version) {
    throw new MissingVersionError(
      `Could not determine a version for '${sourceDb}'; pass version.`,
    );
  }
  const dest = join(cacheDir(), sourceDb, `${version}.txt`);
  writeTextAtomic(dest, `${built.ids.join("\n")}\n`);
  if (built.retired.size > 0) {
    const lines = retiredLines(built.retired, built.aliases);
    writeTextAtomic(
      join(cacheDir(), sourceDb, `${version}.retired.tsv`),
      `${lines.join("\n")}\n`,
    );
  }
  if (!quiet) console.log(`Wrote ${built.ids.length} ids to ${dest}`);
  return dest;
}
