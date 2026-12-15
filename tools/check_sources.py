#!/usr/bin/env python3
"""Validate the shared source specs once, for all three packages.

The specs in shared/sources/ are data, and the R, Python, and JavaScript
packages read them without any check. A malformed field would surface as a
different suggestion per language, or an error in one of them, and only for the
inputs that reach it. This script fails early instead. The drift CI job runs it
next to tools/sync_shared.py, so every change to shared/ passes through one gate
whichever test suite a contributor runs locally.

    python tools/check_sources.py
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "shared" / "sources"


def check_one(path: Path) -> list[str]:
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    if spec.get("key") != path.stem:
        problems.append(f"key {spec.get('key')!r} does not match the file name")

    pattern = spec.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        problems.append("pattern has to be a non-empty string")
        return problems
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        problems.append(f"pattern does not compile: {exc}")
        return problems
    example = spec.get("example")
    if example is not None and compiled.fullmatch(str(example)) is None:
        problems.append(f"example {example!r} does not match the pattern")

    curie = spec.get("curie")
    norm = spec.get("normalize")
    if curie is not None and norm is not None:
        problems.append("curie and normalize cannot both be set; curie wins")
    if curie is not None:
        problems += _check_curie(curie)
    if norm is not None:
        if norm.get("case") not in ("upper", "lower"):
            problems.append("normalize.case has to be upper or lower")
        prefix = norm.get("keep_prefix")
        if prefix is not None and (not isinstance(prefix, str) or not prefix):
            problems.append("normalize.keep_prefix has to be a non-empty string")
        unknown = set(norm) - {"case", "keep_prefix"}
        if unknown:
            problems.append(f"unknown normalize keys: {sorted(unknown)}")
    problems += _check_species(spec)
    problems += _check_base_id(spec, compiled)
    if spec.get("protein_one_letter") is not None:
        problems += _check_one_letter(spec["protein_one_letter"], compiled)
    return problems


_CURIE_KEYS = {"prefix", "pad_to", "iri_bases", "alt_prefixes"}


def _is_head(value: object) -> bool:
    """A CURIE prefix: a non-empty string with no ``:`` or ``_``."""
    return isinstance(value, str) and bool(value) and not set(value) & {":", "_"}


def _check_curie(curie: dict) -> list[str]:
    problems: list[str] = []
    unknown = set(curie) - _CURIE_KEYS
    if unknown:
        problems.append(f"unknown curie keys: {sorted(unknown)}")
    if not _is_head(curie.get("prefix")):
        problems.append("curie.prefix has to be a non-empty string without : or _")
    pad_to = curie.get("pad_to")
    if pad_to is not None and (not isinstance(pad_to, int) or pad_to < 1):
        problems.append("curie.pad_to has to be a positive integer")
    alt = curie.get("alt_prefixes")
    if alt is not None:
        if not isinstance(alt, list) or not all(_is_head(a) for a in alt):
            problems.append(
                "curie.alt_prefixes has to be a list of strings without : or _"
            )
        else:
            heads = [str(curie.get("prefix")).lower()] + [a.lower() for a in alt]
            if len(set(heads)) != len(heads):
                problems.append("curie.alt_prefixes repeats a prefix, ignoring case")
    bases = curie.get("iri_bases")
    if bases is not None:
        ok = isinstance(bases, list) and all(
            isinstance(b, str)
            and b.startswith(("http://", "https://"))
            and b.endswith(("/", "#"))
            for b in bases
        )
        if not ok:
            problems.append(
                "curie.iri_bases has to be a list of http(s) IRIs ending in / or #"
            )
    return problems


_SCHEMES = {"ensembl_prefix", "uniprot_organism"}


def _check_species(spec: dict) -> list[str]:
    block = spec.get("species")
    aware = bool(spec.get("species_aware", False))
    if block is None:
        return ["species_aware is true but there is no species block"] if aware else []
    problems: list[str] = []
    if not aware:
        problems.append("a species block needs species_aware: true")
    if block.get("scheme") not in _SCHEMES:
        problems.append(f"species.scheme has to be one of {sorted(_SCHEMES)}")
    entries = block.get("map")
    if not isinstance(entries, list) or not entries:
        return [*problems, "species.map has to be a non-empty list"]
    names: list[str] = []
    taxa: list[int] = []
    for i, entry in enumerate(entries):
        for key in ("name", "common"):
            value = entry.get(key)
            if not isinstance(value, str) or not value or value.isdigit():
                problems.append(
                    f"species.map[{i}].{key} has to be a non-numeric string"
                )
            else:
                names.append(value.lower())
        taxon = entry.get("taxon")
        if isinstance(taxon, bool) or not isinstance(taxon, int) or taxon < 1:
            problems.append(f"species.map[{i}].taxon has to be a positive integer")
        else:
            taxa.append(taxon)
        if block.get("scheme") == "ensembl_prefix" and not isinstance(
            entry.get("prefix"), str
        ):
            problems.append(f"species.map[{i}].prefix has to be a string")
    if len(set(names)) != len(names):
        problems.append("species.map repeats a name or common name, ignoring case")
    if len(set(taxa)) != len(taxa):
        problems.append("species.map repeats a taxon")
    return problems


def _check_base_id(spec: dict, compiled: re.Pattern) -> list[str]:
    rule = spec.get("base_id")
    if rule is None:
        return []
    if not isinstance(rule, dict) or set(rule) != {"strip"}:
        return ["base_id has to have exactly one key, strip"]
    strip = rule["strip"]
    if not isinstance(strip, str) or not strip.endswith("$"):
        return ["base_id.strip has to be a regex string anchored with $"]
    try:
        stripper = re.compile(strip)
    except re.error as exc:
        return [f"base_id.strip does not compile: {exc}"]
    example = spec.get("example")
    if example is not None:
        base = stripper.sub("", str(example), count=1)
        if base != str(example):
            return [f"base_id.strip changes the example {example!r}"]
        if compiled.fullmatch(base) is None:
            return ["the base id of the example does not match the pattern"]
    return []


_CODE_KEY = re.compile(r"[A-Z]|\*|Ter")
_CODE_VALUE = re.compile("[A-Z][a-z]{2}")


def _three_letter(codes: dict, s: str) -> str:
    """The normalization rule the packages apply (see _pattern.three_letter)."""
    keys = sorted(codes, key=lambda k: (-len(k), k))
    tokens = re.compile("|".join(re.escape(k) for k in keys))
    ref, _, desc = s.partition(":")
    body = desc[len("p.") :]
    return f"{ref}:p.{tokens.sub(lambda m: codes[m.group()], body)}"


def _check_one_letter(block: dict, compiled: re.Pattern) -> list[str]:
    unknown = set(block) - {"pattern", "codes", "examples"}
    if unknown:
        return [f"unknown protein_one_letter keys: {sorted(unknown)}"]
    try:
        one = re.compile(block.get("pattern", ""))
    except (re.error, TypeError) as exc:
        return [f"protein_one_letter.pattern does not compile: {exc}"]
    codes = block.get("codes")
    if not isinstance(codes, dict) or not codes:
        return ["protein_one_letter.codes has to be a non-empty map"]
    problems: list[str] = []
    for key, value in codes.items():
        if not isinstance(key, str) or not _CODE_KEY.fullmatch(key):
            problems.append(
                f"protein_one_letter.codes key {key!r} is not A-Z, * or Ter"
            )
        if not isinstance(value, str) or not _CODE_VALUE.fullmatch(value):
            problems.append(f"protein_one_letter.codes value {value!r} is not Xxx")
    if problems:
        return problems
    examples = block.get("examples") or {}
    if not examples:
        problems.append("protein_one_letter.examples has to list at least one pair")
    for given, expected in examples.items():
        if one.fullmatch(given) is None:
            problems.append(f"example {given!r} does not match the one-letter pattern")
        elif compiled.fullmatch(given) is not None:
            problems.append(f"example {given!r} already matches the main pattern")
        elif _three_letter(codes, given) != expected:
            problems.append(f"example {given!r} does not normalize to {expected!r}")
        elif compiled.fullmatch(expected) is None:
            problems.append(f"{expected!r} does not match the main pattern")
    return problems


def main() -> int:
    failed = False
    for path in sorted(SOURCES.glob("*.yaml")):
        for problem in check_one(path):
            failed = True
            print(f"{path.relative_to(ROOT)}: {problem}")
    if failed:
        return 1
    print(f"  {len(list(SOURCES.glob('*.yaml')))} source specs are well formed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
