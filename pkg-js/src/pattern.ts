// Pattern mode: offline, deterministic checks against a source regex. Mirrors
// pkg-py/src/biobouncer/_pattern.py. The regexes use ASCII classes so R
// (PCRE), Python (re), and JavaScript (RegExp) agree element for element.
//
// Every check gives a verdict with a suggestion kind that says where the
// suggestion came from: "format" for the same id written differently,
// "replaced" for a retired id and its successor, "alias" for an alias of one
// approved symbol, and "nearest" for an edit-distance guess. Pattern mode only
// makes "format" suggestions.
//
// An invalid verdict also has a reason, and a valid one has none. When several
// reasons apply, the first in REASONS wins. Pattern mode gives only the first
// three: "wrong_prefix", "malformed", and "species_mismatch".

import type { SourceSpec } from "./registry";

/**
 * Where a suggestion came from. `format`: the same id written differently
 * (case, zero padding, prefix spelling, surrounding whitespace, an underscore or
 * IRI form). `replaced`: the successor of a retired, merged, obsolete, or
 * secondary id. `alias`: the approved symbol for an alias. `nearest`: an
 * edit-distance guess, which `Report.repair()` applies only with `fuzzy: true`.
 */
export type SuggestionKind = "format" | "replaced" | "alias" | "nearest";

export const FORMAT: SuggestionKind = "format";
export const REPLACED: SuggestionKind = "replaced";
export const ALIAS: SuggestionKind = "alias";
export const NEAREST: SuggestionKind = "nearest";

/**
 * Why an input is invalid. When several codes apply, the first in this list
 * wins. `wrong_prefix`: a CURIE whose prefix belongs to another source, such as
 * `GO:0006915` checked against `mondo` (only a source with a CURIE prefix gives
 * it). `malformed`: not the source's shape, including surrounding whitespace,
 * an empty value, and anything a `format` suggestion fixes. `species_mismatch`:
 * a well-formed id of another species than the one asked for. `not_current`:
 * known to the source but not a current id (retired, obsolete, merged,
 * secondary, withdrawn, an inactive UniProt entry, or an HGNC previous or alias
 * symbol). `not_found`: well formed, but absent from the snapshot or the source;
 * a `nearest` suggestion keeps this reason.
 */
export type Reason =
  | "wrong_prefix"
  | "malformed"
  | "species_mismatch"
  | "not_current"
  | "not_found";

export const WRONG_PREFIX: Reason = "wrong_prefix";
export const MALFORMED: Reason = "malformed";
export const SPECIES_MISMATCH: Reason = "species_mismatch";
export const NOT_CURRENT: Reason = "not_current";
export const NOT_FOUND: Reason = "not_found";

/** The reason codes in precedence order: when several apply, the first wins. */
export const REASONS: readonly Reason[] = [
  WRONG_PREFIX,
  MALFORMED,
  SPECIES_MISMATCH,
  NOT_CURRENT,
  NOT_FOUND,
];

/** One verdict: the shape every mode returns for a single input. */
export interface Verdict {
  valid: boolean;
  normalized: string | null;
  suggestion: string | null;
  suggestionKind: SuggestionKind | null;
  reason: Reason | null;
}

/** An invalid verdict with its reason, and a suggestion and its kind or neither. */
export function invalid(
  reason: Reason,
  suggestion: string | null = null,
  kind: SuggestionKind | null = null,
): Verdict {
  if (suggestion === null || suggestion === "") {
    return {
      valid: false,
      normalized: null,
      suggestion: null,
      suggestionKind: null,
      reason,
    };
  }
  return { valid: false, normalized: null, suggestion, suggestionKind: kind, reason };
}

/** A valid verdict for a well-formed id, with its normalized form. */
export function validVerdict(normalized: string): Verdict {
  return {
    valid: true,
    normalized,
    suggestion: null,
    suggestionKind: null,
    reason: null,
  };
}

const compiled = new Map<string, RegExp>();

/** Whether `s` matches `pattern` in full. */
export function matches(pattern: string, s: string): boolean {
  let re = compiled.get(pattern);
  if (re === undefined) {
    // Wrap in a non-capturing group so the anchors bind to the whole pattern,
    // not just one branch of a top-level alternation. No flags: JS `$` without
    // `m` matches only true end-of-input, equal to Python's re.fullmatch.
    re = new RegExp(`^(?:${pattern})$`);
    compiled.set(pattern, re);
  }
  return re.test(s);
}

// Leading and trailing whitespace that makes an input invalid: the Unicode
// White_Space characters plus U+FEFF (a byte order mark). R and Python strip the
// same set, so an input trims to the same value in every language. U+200B (zero
// width space) is not in the set.
const WHITESPACE = new Set(
  "\t\n\v\f\r \x85\xa0\u1680" +
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a" +
    "\u2028\u2029\u202f\u205f\u3000\ufeff",
);

/** `s` without leading or trailing whitespace (the set above). Inner whitespace stays. */
export function trim(s: string): string {
  let start = 0;
  let end = s.length;
  // Every character in the set is one UTF-16 code unit, so indexing is safe.
  while (start < end && WHITESPACE.has(s.charAt(start))) start++;
  while (end > start && WHITESPACE.has(s.charAt(end - 1))) end--;
  return start === 0 && end === s.length ? s : s.slice(start, end);
}

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

const residueTokens = new Map<Record<string, string>, RegExp>();

/** One regex over the residue codes, longest first, so "Ter" wins over "T". */
function residueTokenRegExp(codes: Record<string, string>): RegExp {
  let re = residueTokens.get(codes);
  if (re === undefined) {
    const keys = Object.keys(codes).sort((a, b) =>
      a.length !== b.length ? b.length - a.length : a < b ? -1 : a > b ? 1 : 0,
    );
    re = new RegExp(keys.map(escapeRegExp).join("|"), "g");
    residueTokens.set(codes, re);
  }
  return re;
}

/**
 * The three-letter form of a one-letter HGVS protein description. `s` matches
 * the block's one-letter pattern. The reference part, up to the first colon, is
 * kept as written. In the description after `p.`, each residue token is replaced
 * through the block's `codes` table; digits, `_`, brackets, and the lowercase
 * keywords (`del`, `dup`, `ins`, `delins`, `fs`) are left alone.
 */
export function threeLetter(
  block: NonNullable<SourceSpec["protein_one_letter"]>,
  s: string,
): string {
  const [ref, , desc] = partitionFirst(s, ":");
  const body = desc.slice("p.".length);
  const codes = block.codes;
  return `${ref}:p.${body.replace(residueTokenRegExp(codes), (m) => codes[m] ?? m)}`;
}

/**
 * The normalized form of `s` when it is a valid shape, else null. An input that
 * matches the source pattern is its own normalized form. An HGVS protein
 * description in one-letter codes normalizes to the three-letter form.
 */
export function canonicalForm(spec: SourceSpec, s: string): string | null {
  if (matches(spec.pattern, s)) return s;
  const block = spec.protein_one_letter;
  if (block && matches(block.pattern, s)) return threeLetter(block, s);
  return null;
}

const baseIdRules = new Map<string, RegExp>();

/**
 * The id that cache and remote modes look up for a well-formed `ident`. A source
 * with a `base_id.strip` rule drops the first match of that regex, so a
 * versioned Ensembl id or a UniProt isoform looks up its base record. Any other
 * id is its own base.
 */
export function baseId(spec: SourceSpec, ident: string): string {
  const rule = spec.base_id?.strip;
  if (!rule) return ident;
  let re = baseIdRules.get(rule);
  if (re === undefined) {
    re = new RegExp(rule);
    baseIdRules.set(rule, re);
  }
  return ident.replace(re, "");
}

const DIGITS = /^[0-9]+$/;

/** Split on the first occurrence of `sep`: [head, found, tail]. */
export function partitionFirst(s: string, sep: string): [string, boolean, string] {
  const i = s.indexOf(sep);
  if (i < 0) return [s, false, ""];
  return [s.slice(0, i), true, s.slice(i + sep.length)];
}

/**
 * `s` with a listed IRI base removed, and whether one was removed. A base
 * matches in http or https, whichever scheme the spec writes, and only when
 * something follows it.
 */
function stripIri(bases: readonly string[], s: string): [string, boolean] {
  for (const base of bases) {
    const i = base.indexOf("://");
    const tail = i < 0 ? base : base.slice(i + 3);
    for (const scheme of ["http://", "https://"]) {
      const full = scheme + tail;
      if (s.length > full.length && s.startsWith(full)) {
        return [s.slice(full.length), true];
      }
    }
  }
  return [s, false];
}

/** The index of the first `:` or `_` in `s`, or -1 when there is none. */
function firstSeparator(s: string): number {
  for (let i = 0; i < s.length; i++) {
    const ch = s.charAt(i);
    if (ch === ":" || ch === "_") return i;
  }
  return -1;
}

/**
 * The canonical CURIE for another spelling of the same id, or null. Accepted
 * spellings: a prefix in any case, the prefix or one of `alt_prefixes` followed
 * by `:` or `_`, an IRI under one of `iri_bases` with a `PREFIX_LOCAL` or
 * `PREFIX:LOCAL` tail, and (outside an IRI) a bare local id. A digit-only local
 * id is zero-padded to `pad_to`. The local id is tried as written, then upper
 * case, then lower case, and the first candidate that matches the pattern wins.
 */
function curieSuggest(
  spec: SourceSpec,
  curie: NonNullable<SourceSpec["curie"]>,
  s: string,
): string | null {
  const prefix = curie.prefix;
  const heads = new Set(
    [prefix, ...(curie.alt_prefixes ?? [])].map((p) => p.toLowerCase()),
  );
  const [rest, fromIri] = stripIri(curie.iri_bases ?? [], s);
  const cut = firstSeparator(rest);
  let head: string;
  let local: string;
  if (cut < 0) {
    if (fromIri) return null;
    head = prefix;
    local = rest;
  } else {
    head = rest.slice(0, cut);
    local = rest.slice(cut + 1);
  }
  if (!heads.has(head.toLowerCase())) return null;
  const padTo = curie.pad_to;
  if (padTo && DIGITS.test(local)) {
    local = local.padStart(padTo, "0");
  }
  for (const form of [local, local.toUpperCase(), local.toLowerCase()]) {
    const candidate = `${prefix}:${form}`;
    if (candidate !== s && matches(spec.pattern, candidate)) return candidate;
  }
  return null;
}

// The head of a CURIE: a letter, then letters, digits, dots, or hyphens.
const CURIE_HEAD = /^[A-Za-z][A-Za-z0-9.-]*$/;

/**
 * Whether `s` is a CURIE whose prefix belongs to another source. Only a source
 * with a `curie` block reads prefixes. `s` is a trimmed input that does not
 * match the pattern. After one of `iri_bases` is removed, the value splits at
 * its first `:` (or, inside such an IRI, its first `:` or `_`, as an OBO PURL
 * tail writes it). The part before is the prefix: a letter, then letters,
 * digits, dots, or hyphens. The part after is not empty and does not start with
 * `/`, so an unlisted IRI such as `http://example.org/x` is not read as the
 * prefix `http`. The input is a foreign CURIE when that prefix is neither
 * `prefix` nor one of `alt_prefixes`, ignoring case, and the part after it does
 * not start with one of them and a `:` or `_`. So a namespace in front of this
 * source's own id, as in `obo:MONDO_0005148`, is not read as another source.
 */
function foreignPrefix(spec: SourceSpec, s: string): boolean {
  const curie = spec.curie;
  if (!curie) return false;
  const [rest, fromIri] = stripIri(curie.iri_bases ?? [], s);
  const cut = fromIri ? firstSeparator(rest) : rest.indexOf(":");
  if (cut < 0) return false;
  const head = rest.slice(0, cut);
  const local = rest.slice(cut + 1);
  if (local === "" || local.startsWith("/") || !CURIE_HEAD.test(head)) return false;
  const heads = new Set(
    [curie.prefix, ...(curie.alt_prefixes ?? [])].map((p) => p.toLowerCase()),
  );
  if (heads.has(head.toLowerCase())) return false;
  // A namespace in front of this source's own id, as in obo:MONDO_0005148, does
  // not name another source.
  const inner = firstSeparator(local);
  return !(inner > 0 && heads.has(local.slice(0, inner).toLowerCase()));
}

/**
 * The reason for an input that is not a well-formed id as given. `s` has
 * surrounding whitespace or does not match the pattern. The reason is
 * "wrong_prefix" when its trimmed value is a CURIE of another source, else
 * "malformed".
 */
export function malformedReason(spec: SourceSpec, s: string): Reason {
  const trimmed = trim(s);
  if (canonicalForm(spec, trimmed) === null && foreignPrefix(spec, trimmed)) {
    return WRONG_PREFIX;
  }
  return MALFORMED;
}

/**
 * A format repair for an input that does not match the pattern, or null. A
 * source with a `curie` block repairs through it; otherwise a `normalize` block
 * folds the case. The candidate always matches the pattern. Surrounding
 * whitespace is handled by the callers, which trim first.
 */
export function suggest(spec: SourceSpec, s: string): string | null {
  const curie = spec.curie;
  if (curie) return curieSuggest(spec, curie, s);

  const norm = spec.normalize;
  if (norm && (norm.case === "upper" || norm.case === "lower")) {
    const fold = (t: string) =>
      norm.case === "upper" ? t.toUpperCase() : t.toLowerCase();
    let candidate = fold(s);
    // A literal prefix keeps the spelling the spec gives it; only the rest folds.
    const prefix = norm.keep_prefix;
    if (prefix && s.toLowerCase().startsWith(prefix.toLowerCase())) {
      candidate = prefix + fold(s.slice(prefix.length));
    }
    if (candidate !== s && matches(spec.pattern, candidate)) return candidate;
  }
  return null;
}

// ENS, a greedy species code, one feature letter, then 11 digits. The greedy
// [A-Z]* plus the single [EFGPT] yields "" for ENSG... and "MUS" for ENSMUSG...
const ENSEMBL_ID = /^ENS([A-Z]*)[EFGPT][0-9]{11}$/;

/** The species code between ENS and the feature letter of a base id, or null. */
function ensemblIdPrefix(ident: string): string | null {
  const m = ENSEMBL_ID.exec(ident);
  if (m === null) return null;
  return m[1] ?? "";
}

/** The species map entry for a canonical species name, or null. */
export function speciesEntry(
  spec: SourceSpec,
  species: string | null,
): NonNullable<SourceSpec["species"]>["map"][number] | null {
  if (species === null || !spec.species) return null;
  for (const entry of spec.species.map) {
    if (entry.name === species) return entry;
  }
  return null;
}

/**
 * Whether `ident` is consistent with the requested `species`, a canonical name
 * from the species map (or null for no species). Only the `ensembl_prefix`
 * scheme is read from the id itself, and it reads the base id, so a versioned id
 * is checked like its base. A non-Ensembl-shaped id passes; the pattern decides
 * shape.
 */
export function speciesOk(
  spec: SourceSpec,
  ident: string,
  species: string | null,
): boolean {
  const entry = speciesEntry(spec, species);
  if (entry === null) return true;
  if (spec.species?.scheme !== "ensembl_prefix") return true;
  const idPrefix = ensemblIdPrefix(baseId(spec, ident));
  if (idPrefix === null) return true;
  return idPrefix === (entry.prefix ?? null);
}

/**
 * The pattern-mode verdict for one input. An input with leading or trailing
 * whitespace is invalid. Its suggestion is the trimmed value's normalized form
 * when that is valid, or the trimmed value's own repair, and its kind is
 * "format". An input that does not match the pattern is "wrong_prefix" or
 * "malformed" (see malformedReason), and so is an input with whitespace. A
 * well-formed id of another species than the one asked for is
 * "species_mismatch".
 */
export function checkOne(
  spec: SourceSpec,
  s: string,
  species: string | null = null,
): Verdict {
  const trimmed = trim(s);
  if (trimmed !== s) {
    const inner = checkOne(spec, trimmed, species);
    const reason = malformedReason(spec, s);
    if (inner.valid) return invalid(reason, inner.normalized, FORMAT);
    return invalid(reason, inner.suggestion, FORMAT);
  }
  const canonical = canonicalForm(spec, s);
  if (canonical !== null) {
    if (speciesOk(spec, canonical, species)) return validVerdict(canonical);
    return invalid(SPECIES_MISMATCH);
  }
  const reason = malformedReason(spec, s);
  const candidate = suggest(spec, s);
  if (candidate !== null && speciesOk(spec, candidate, species)) {
    return invalid(reason, candidate, FORMAT);
  }
  return invalid(reason);
}
