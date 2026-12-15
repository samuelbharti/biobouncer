"""Pattern mode: offline, deterministic checks against a source regex.

The regexes live in the shared spec and use ASCII classes so that R (PCRE),
Python (re), and JavaScript (RegExp) agree element for element.

Every check returns ``(valid, normalized, suggestion, suggestion_kind,
reason)``. The kind says where a suggestion came from: ``"format"`` for the same
id written differently, ``"replaced"`` for a retired id and its successor,
``"alias"`` for an alias of one approved symbol, and ``"nearest"`` for an
edit-distance guess. Pattern mode only ever makes ``"format"`` suggestions.

The reason says why an invalid input is invalid, and is None for a valid one.
When several reasons apply, the first in ``REASONS`` wins: ``"wrong_prefix"``
(a CURIE of another source), ``"malformed"`` (not the source's shape, including
surrounding whitespace and anything a ``"format"`` suggestion fixes),
``"species_mismatch"``, ``"not_current"`` (retired, obsolete, merged, secondary,
withdrawn, or an alias), then ``"not_found"``. Pattern mode gives only the first
three.
"""

from __future__ import annotations

import functools
import re

from ._registry import Source

FORMAT = "format"
REPLACED = "replaced"
ALIAS = "alias"
NEAREST = "nearest"

WRONG_PREFIX = "wrong_prefix"
MALFORMED = "malformed"
SPECIES_MISMATCH = "species_mismatch"
NOT_CURRENT = "not_current"
NOT_FOUND = "not_found"
# The reason codes in precedence order: when several apply, the first wins.
REASONS = (WRONG_PREFIX, MALFORMED, SPECIES_MISMATCH, NOT_CURRENT, NOT_FOUND)

_LOCAL_DIGITS = re.compile("[0-9]+")

# ENS, a greedy species code, one feature letter, then 11 digits. The greedy
# [A-Z]* plus the single [EFGPT] yields "" for ENSG... and "MUS" for ENSMUSG...
_ENSEMBL_ID = re.compile("^ENS([A-Z]*)[EFGPT][0-9]{11}$")

# Leading and trailing whitespace that makes an input invalid: the Unicode
# White_Space characters plus U+FEFF (a byte order mark). R and JavaScript strip
# the same set, so an input trims to the same value in every language.
WHITESPACE = (
    "\t\n\v\f\r \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000\ufeff"
)

# The head of a CURIE: a letter, then letters, digits, dots, or hyphens.
_CURIE_HEAD = re.compile("[A-Za-z][A-Za-z0-9.-]*")

Verdict = tuple[bool, "str | None", "str | None", "str | None", "str | None"]


@functools.lru_cache(maxsize=256)
def _compiled(pattern: str) -> re.Pattern:
    return re.compile(pattern)


def matches(pattern: str, s: str) -> bool:
    """Whether ``s`` matches ``pattern`` in full."""
    return _compiled(pattern).fullmatch(s) is not None


def trim(s: str) -> str:
    """``s`` without leading or trailing whitespace (see ``WHITESPACE``)."""
    return s.strip(WHITESPACE)


@functools.lru_cache(maxsize=16)
def _residue_tokens(keys: tuple[str, ...]) -> re.Pattern:
    """One regex over the residue codes, longest first, so "Ter" wins over "T"."""
    ordered = sorted(keys, key=lambda k: (-len(k), k))
    return re.compile("|".join(re.escape(k) for k in ordered))


def three_letter(block: dict, s: str) -> str:
    """The three-letter form of a one-letter HGVS protein description.

    ``s`` is a full id that matches the block's one-letter pattern. The
    reference part, up to the first colon, is kept as written. In the
    description after ``p.``, each residue token is replaced through the block's
    ``codes`` table; digits, ``_``, brackets, and the lowercase keywords (``del``,
    ``dup``, ``ins``, ``delins``, ``fs``) are left alone.
    """
    codes = block["codes"]
    ref, _, desc = s.partition(":")
    body = desc[len("p.") :]
    tokens = _residue_tokens(tuple(codes))
    return f"{ref}:p.{tokens.sub(lambda m: codes[m.group()], body)}"


def canonical_form(source: Source, s: str) -> str | None:
    """The normalized form of ``s`` when it is a valid shape, else None.

    An input that matches the source pattern is its own normalized form. An HGVS
    protein description in one-letter codes normalizes to the three-letter form.
    """
    if matches(source.pattern, s):
        return s
    block = source.protein_one_letter
    if block and matches(block["pattern"], s):
        return three_letter(block, s)
    return None


def base_id(source: Source, ident: str) -> str:
    """The id that cache and remote modes look up for a well-formed ``ident``.

    A source with a ``base_id.strip`` rule drops the first match of that regex, so
    a versioned Ensembl id or a UniProt isoform looks up its base record. Any
    other id is its own base.
    """
    rule = source.base_id
    if not rule:
        return ident
    return _compiled(rule["strip"]).sub("", ident, count=1)


def _strip_iri(bases: list[str], s: str) -> tuple[str, bool]:
    """``s`` with a listed IRI base removed, and whether one was removed.

    A base matches in http or https, whichever scheme the spec writes, and only
    when something follows it.
    """
    for base in bases:
        tail = base.split("://", 1)[-1]
        for scheme in ("http://", "https://"):
            full = scheme + tail
            if len(s) > len(full) and s.startswith(full):
                return s[len(full) :], True
    return s, False


def _first_separator(s: str) -> int:
    """The index of the first ``:`` or ``_`` in ``s``, or -1 when there is none."""
    for i, ch in enumerate(s):
        if ch in ":_":
            return i
    return -1


def _curie_suggest(source: Source, s: str) -> str | None:
    """The canonical CURIE for another spelling of the same id, or None.

    Accepted spellings: a prefix in any case, the prefix or one of
    ``alt_prefixes`` followed by ``:`` or ``_``, an IRI under one of
    ``iri_bases`` with a ``PREFIX_LOCAL`` or ``PREFIX:LOCAL`` tail, and (outside
    an IRI) a bare local id. A digit-only local id is zero-padded to ``pad_to``.
    The local id is tried as written, then upper case, then lower case, and the
    first candidate that matches the pattern wins.
    """
    curie = source.curie
    prefix = curie["prefix"]
    heads = {p.lower() for p in [prefix, *(curie.get("alt_prefixes") or [])]}
    rest, from_iri = _strip_iri(curie.get("iri_bases") or [], s)
    cut = _first_separator(rest)
    if cut < 0:
        if from_iri:
            return None
        head, local = prefix, rest
    else:
        head, local = rest[:cut], rest[cut + 1 :]
    if head.lower() not in heads:
        return None
    pad_to = curie.get("pad_to")
    if pad_to and _LOCAL_DIGITS.fullmatch(local):
        local = local.zfill(int(pad_to))
    for form in (local, local.upper(), local.lower()):
        candidate = f"{prefix}:{form}"
        if candidate != s and matches(source.pattern, candidate):
            return candidate
    return None


def _foreign_prefix(source: Source, s: str) -> bool:
    """Whether ``s`` is a CURIE whose prefix belongs to another source.

    Only a source with a ``curie`` block reads prefixes. ``s`` is a trimmed input
    that does not match the pattern. After one of ``iri_bases`` is removed, the
    value splits at its first ``:`` (or, inside such an IRI, its first ``:`` or
    ``_``, as an OBO PURL tail writes it). The part before is the prefix: a
    letter, then letters, digits, dots, or hyphens. The part after is not empty
    and does not start with ``/``, so an unlisted IRI such as
    ``http://example.org/x`` is not read as the prefix ``http``. The input is a
    foreign CURIE when that prefix is neither ``prefix`` nor one of
    ``alt_prefixes``, ignoring case, and the part after it does not start with
    one of them and a ``:`` or ``_``. So a namespace in front of this source's
    own id, as in ``obo:MONDO_0005148``, is not read as another source.
    """
    curie = source.curie
    if not curie:
        return False
    rest, from_iri = _strip_iri(curie.get("iri_bases") or [], s)
    cut = _first_separator(rest) if from_iri else rest.find(":")
    if cut < 0:
        return False
    head, local = rest[:cut], rest[cut + 1 :]
    if not local or local.startswith("/") or not _CURIE_HEAD.fullmatch(head):
        return False
    heads = {p.lower() for p in [curie["prefix"], *(curie.get("alt_prefixes") or [])]}
    if head.lower() in heads:
        return False
    inner = _first_separator(local)
    return not (inner > 0 and local[:inner].lower() in heads)


def malformed_reason(source: Source, s: str) -> str:
    """The reason for an input that is not a well-formed id as given.

    ``s`` has surrounding whitespace or does not match the pattern. The reason
    is ``"wrong_prefix"`` when its trimmed value is a CURIE of another source,
    else ``"malformed"``.
    """
    trimmed = trim(s)
    if canonical_form(source, trimmed) is None and _foreign_prefix(source, trimmed):
        return WRONG_PREFIX
    return MALFORMED


def _suggest(source: Source, s: str) -> str | None:
    """A format repair for an input that does not match the pattern, or None.

    A source with a ``curie`` block repairs through it; otherwise a
    ``normalize`` block folds the case. The candidate always matches the pattern.
    Surrounding whitespace is handled by the callers, which trim first.
    """
    if source.curie:
        return _curie_suggest(source, s)

    norm = source.normalize
    if norm and norm.get("case") in ("upper", "lower"):
        fold = str.upper if norm["case"] == "upper" else str.lower
        candidate = fold(s)
        # A literal prefix keeps the spelling the spec gives it; only the rest folds.
        prefix = norm.get("keep_prefix")
        if prefix and s.lower().startswith(prefix.lower()):
            candidate = prefix + fold(s[len(prefix) :])
        if candidate != s and matches(source.pattern, candidate):
            return candidate
    return None


def _ensembl_id_prefix(ident: str) -> str | None:
    """Return the species code between ENS and the feature letter.

    Returns "" for a human id (ENSG...), the code for other species (for
    example "MUS" for ENSMUSG...), or None when ``ident`` is not an Ensembl
    stable id. ``ident`` is a base id, with no version.
    """
    m = _ENSEMBL_ID.match(ident)
    if m is None:
        return None
    return m.group(1)


def species_entry(source: Source, species: str | None) -> dict | None:
    """The species map entry for a canonical species name, or None."""
    if species is None or not source.species:
        return None
    for entry in source.species.get("map", []):
        if entry.get("name") == species:
            return entry
    return None


def _species_ok(source: Source, ident: str, species: str | None) -> bool:
    """Whether ``ident`` is consistent with the requested ``species``.

    ``species`` is a canonical name from the species map (or None for no
    species). Only the ``ensembl_prefix`` scheme is read from the id itself; the
    species check reads the base id, so a versioned id is checked like its base.
    A non-Ensembl-shaped id passes; the pattern decides shape.
    """
    entry = species_entry(source, species)
    if entry is None:
        return True
    if source.species.get("scheme") != "ensembl_prefix":
        return True
    id_prefix = _ensembl_id_prefix(base_id(source, ident))
    if id_prefix is None:
        return True
    return id_prefix == entry.get("prefix")


def check_one(source: Source, s: str, species: str | None = None) -> Verdict:
    """Return ``(valid, normalized, suggestion, suggestion_kind, reason)``.

    An input with leading or trailing whitespace is invalid. Its suggestion is
    the trimmed value when that is valid, or the trimmed value's own repair, and
    its kind is ``"format"``. An input that does not match the pattern is
    ``"wrong_prefix"`` or ``"malformed"`` (see ``malformed_reason``), and so is an
    input with whitespace. A well-formed id of another species than the one
    asked for is ``"species_mismatch"``.
    """
    trimmed = trim(s)
    if trimmed != s:
        valid, normalized, suggestion, _, _ = check_one(source, trimmed, species)
        reason = malformed_reason(source, s)
        if valid:
            return False, None, normalized, FORMAT, reason
        if suggestion is not None:
            return False, None, suggestion, FORMAT, reason
        return False, None, None, None, reason
    canonical = canonical_form(source, s)
    if canonical is not None:
        if _species_ok(source, canonical, species):
            return True, canonical, None, None, None
        return False, None, None, None, SPECIES_MISMATCH
    reason = malformed_reason(source, s)
    candidate = _suggest(source, s)
    if candidate is not None and _species_ok(source, candidate, species):
        return False, None, candidate, FORMAT, reason
    return False, None, None, None, reason
