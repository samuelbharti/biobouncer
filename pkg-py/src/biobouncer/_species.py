"""Read the ``species`` argument against a source's species map."""

from __future__ import annotations

import numbers
import os
import sys
import warnings

from ._registry import Source


class UnknownSpeciesError(ValueError):
    """Raised when a species value is not in the source's species map."""


class SpeciesIgnoredWarning(UserWarning):
    """Warned when a species is given for a source that does not check species."""


_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__)) + os.sep


def _outside_stacklevel() -> int:
    """The ``stacklevel`` that points a warning at the first caller outside the
    package, so ``check_id`` and ``report`` both warn at the user's line."""
    frame = sys._getframe(1)
    level = 1
    while frame is not None and frame.f_code.co_filename.startswith(_PACKAGE_DIR):
        frame = frame.f_back
        level += 1
    return level


def _describe(value: object) -> str:
    """A species value as the error text shows it: a string in single quotes."""
    if isinstance(value, str):
        return f"'{value}'"
    return str(value)


def _accepted(source: Source) -> str:
    entries = source.species.get("map", [])
    return ", ".join(
        f"{e['name']} ({e['common']}, taxon {e['taxon']})" for e in entries
    )


def _unknown(source: Source, value: object) -> UnknownSpeciesError:
    return UnknownSpeciesError(
        f"Unknown species {_describe(value)} for '{source.key}'. "
        f"Use one of: {_accepted(source)}."
    )


def _taxon_entry(source: Source, taxon: int) -> dict | None:
    for entry in source.species.get("map", []):
        if entry.get("taxon") == taxon:
            return entry
    return None


def _name_entry(source: Source, name: str) -> dict | None:
    folded = name.lower()
    for entry in source.species.get("map", []):
        names = (entry.get("name"), entry.get("common"))
        if any(isinstance(n, str) and n.lower() == folded for n in names):
            return entry
    return None


def resolve_species(source: Source, species: object) -> str | None:
    """The canonical species name for ``species``, or None when there is none.

    A source with a species map accepts the map's ``name`` or ``common`` name in
    any case, or a taxon id as an integer or a string of ASCII digits. Any other
    value raises ``UnknownSpeciesError``, which lists what the source accepts.

    A source without a species map does not check species: a given species is
    dropped (the result's ``species`` is None) and ``SpeciesIgnoredWarning`` is
    warned once for the call.
    """
    if species is None:
        return None
    if not source.species:
        warnings.warn(
            f"The species argument is ignored for '{source.key}', which does not "
            "check species.",
            SpeciesIgnoredWarning,
            stacklevel=_outside_stacklevel(),
        )
        return None
    entry = None
    if isinstance(species, numbers.Integral) and not isinstance(species, bool):
        entry = _taxon_entry(source, int(species))
    elif isinstance(species, str):
        if species.isascii() and species.isdigit():
            entry = _taxon_entry(source, int(species))
        else:
            entry = _name_entry(source, species)
    if entry is None:
        raise _unknown(source, species)
    return entry["name"]
