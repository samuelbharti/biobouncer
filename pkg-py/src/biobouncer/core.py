"""Public entry points: check_id and is_valid_id."""

from __future__ import annotations

import math
import numbers
from collections.abc import Iterable, Mapping

from ._cache import (
    Snapshot,
    cache_check,
    default_cache_version,
    no_default_snapshot_error,
    require_snapshot,
)
from ._pattern import check_one
from ._registry import Source, get_source
from ._remote import _utc_stamp, remote_verdicts
from ._result import Result
from ._species import resolve_species

_KNOWN_MODES = ("pattern", "cache", "remote", "existence")
_ON_ERROR = ("raise", "indeterminate")


class InvalidModeError(ValueError):
    """Raised when ``how`` is not one of the supported checking modes."""


def _is_pyarrow_scalar(x: object) -> bool:
    return type(x).__module__.startswith("pyarrow") and hasattr(x, "as_py")


def _is_scalar(x: object) -> bool:
    return isinstance(x, str) or not isinstance(x, Iterable)


def _is_table(x: object) -> bool:
    """Whether ``x`` is two-dimensional: a data frame, a table, or a 2-D array."""
    shape = getattr(x, "shape", None)
    return isinstance(shape, tuple) and len(shape) >= 2


def reject_table(x: object) -> None:
    """Raise ``TypeError`` for a data frame or a 2-D array.

    Iterating a data frame yields its column names (pandas) or whole columns
    (polars, pyarrow), so a frame passed by mistake would be checked as the wrong
    values. One column is required, the way R refuses a data.frame.
    """
    if _is_table(x):
        raise TypeError(
            f"x has to be one column of identifiers, got a 2-D "
            f"{type(x).__name__}. Pass a single column, for example df['gene']."
        )


def _as_float(value: object) -> float | None:
    """``value`` as a float when it is a float or a numpy floating scalar."""
    if isinstance(value, float):
        return value
    if (
        type(value).__module__ == "numpy"
        and isinstance(value, numbers.Real)
        and not isinstance(value, numbers.Integral)
    ):
        return float(value)
    return None


def _is_missing(value: object) -> bool:
    """Whether a value is missing, so there is no identifier to check.

    Covers ``None``, a float ``NaN`` (a Python float or any numpy floating
    scalar, float32 included), pandas ``NA`` and ``NaT``, and a pyarrow null
    scalar (``pa.NA``, or a null element of a pyarrow array), so a missing cell
    propagates as ``valid=None`` instead of being checked as the literal string
    ``"None"`` or ``"nan"``.
    """
    if value is None:
        return True
    if _is_pyarrow_scalar(value):
        return not value.is_valid
    number = _as_float(value)
    if number is not None and math.isnan(number):
        return True
    return type(value).__name__ in ("NAType", "NaTType")


def _to_item(index: int, value: object) -> str | None:
    """The string to check for one input element, or None when it is missing.

    A pyarrow scalar is read as its Python value. An integral float (``97490.0``,
    which a pandas integer column with a missing cell holds) is checked as
    ``"97490"``, the way R writes it; any other float keeps ``str()``. A
    ``bytes`` value or a nested container (a row of a 2-D array, a list, a dict)
    raises ``TypeError``, since its text form is not an identifier.
    """
    if _is_pyarrow_scalar(value):
        value = value.as_py()
    if _is_missing(value):
        return None
    if isinstance(value, str):
        return str(value)
    if isinstance(value, bool) or type(value).__name__ == "bool_":
        raise TypeError(
            f"Element {index} is a boolean, not an identifier. "
            "Pass identifiers as strings."
        )
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise TypeError(
            f"Element {index} is {type(value).__name__}, not a string. "
            "Decode it first, for example value.decode('utf-8')."
        )
    if isinstance(value, (Mapping, Iterable)):
        raise TypeError(
            f"Element {index} is a {type(value).__name__}, not an identifier. "
            "Pass a flat sequence of strings."
        )
    number = _as_float(value)
    if number is not None and math.isfinite(number) and number.is_integer():
        return str(int(number))
    return str(value)


def _input_items(x: object) -> list[str | None]:
    """Turn ``x`` (one value or an iterable of values) into strings to check."""
    reject_table(x)
    if _is_scalar(x):
        raw = [x]
    elif type(x).__module__.startswith("pyarrow") and hasattr(x, "to_pylist"):
        raw = x.to_pylist()  # a pyarrow array: plain values, nulls as None
    else:
        raw = list(x)
    return [_to_item(i, value) for i, value in enumerate(raw)]


def _resolve_mode(
    source_db: str, source: Source, how: str, version: object
) -> tuple[str, str | None, Snapshot | None]:
    """The mode that answers, its snapshot version, and the snapshot.

    Cache mode uses the named version, else the pinned ``default_version`` when
    installed, else the newest installed snapshot that is not ``sample``; with
    none of those it raises. Existence mode answers from the same snapshot when
    there is one, and raises like cache mode for a named version that is not
    installed. With no version and no snapshot it checks remotely when the
    source has a resolver, else by pattern.
    """
    if how in ("pattern", "remote"):
        return how, None, None
    if version is not None:
        version = str(version)
        return "cache", version, require_snapshot(source_db, version)
    version = default_cache_version(source_db, source)
    if version is not None:
        return "cache", version, require_snapshot(source_db, version)
    if how == "cache":
        raise no_default_snapshot_error(source_db, source)
    if source.remote:
        return "remote", None, None
    return "pattern", None, None


def check_id(
    x: str | Iterable[str],
    source_db: str,
    how: str = "pattern",
    species: str | int | None = None,
    version: str | None = None,
    refresh: bool = False,
    on_error: str = "raise",
) -> list[Result]:
    """Check one or more identifiers against a source.

    An invalid result's ``reason`` says why it failed, and is None for a valid,
    missing, or indeterminate one. When several codes apply, the first in this
    list wins:

    - ``"wrong_prefix"``: a CURIE whose prefix belongs to another source, such
      as ``"GO:0006915"`` checked against ``"mondo"``. Only a source with a
      CURIE prefix gives it.
    - ``"malformed"``: not the source's shape, including surrounding
      whitespace, an empty value, and anything a ``"format"`` suggestion fixes,
      such as ``"tp53"`` in HGNC cache mode.
    - ``"species_mismatch"``: a well-formed id of another species than
      ``species``.
    - ``"not_current"``: known to the source but not a current id: retired,
      obsolete, merged, secondary, withdrawn, an inactive UniProt entry, or an
      HGNC previous or alias symbol.
    - ``"not_found"``: well formed, but absent from the snapshot or the source.
      A ``"nearest"`` suggestion keeps this reason.

    Pattern mode gives only the first three. Existence mode gives the reason of
    the mode that answered.

    Args:
        x: A string or an iterable of strings (a list, a pandas, polars or
            pyarrow column). A data frame, a 2-D array, or a ``bytes`` element
            raises ``TypeError``. An integral float such as ``97490.0`` is
            checked as ``"97490"``.
        source_db: Source key, for example "mondo". See ``sources()``.
        how: Checking mode. "pattern" and "cache" run offline; "remote" checks
            live existence against the source API. "existence" answers from a
            snapshot when one is installed (the named ``version``, else the
            pinned or newest one that is not ``sample``), otherwise checks
            remotely, and for a source with no resolver checks the pattern.
            Each result's ``how`` names the mode that answered: "pattern",
            "cache", or "remote", never "existence".
        species: Optional species for a species-aware source (``ensembl``,
            ``uniprot``): a name such as ``"mus_musculus"``, a common name such
            as ``"mouse"`` (either in any case), or an NCBI taxon id as an int
            or a digit string (``10090`` or ``"10090"``). Any other value raises
            ``UnknownSpeciesError``. Each result's ``species`` is the canonical
            name. A source without species ignores it: the results carry
            ``species=None`` and the call warns ``SpeciesIgnoredWarning`` once.
        version: Snapshot version for cache and existence modes. In cache mode
            it defaults to the source's pinned version, else the newest
            installed one that is not the bundled ``sample``; pass
            ``version="sample"`` to use the sample. A named version that is not
            installed raises ``MissingSnapshotError`` in both modes. Ignored in
            pattern and remote mode.
        refresh: In remote checks, skip any cached response and refetch. Ignored
            by the offline modes.
        on_error: How a per-id remote failure is handled. "raise" (the default)
            lets the failure unwind the whole call. "indeterminate" leaves just
            that id ``valid=None`` with the failure message in its ``error``
            field and checks the rest of the batch, so one unreachable id does
            not lose the others. Ignored by the offline modes.

    Returns:
        A list of ``Result``, one per input, in the input order.
    """
    results, _ = _check(x, source_db, how, species, version, refresh, on_error)
    return results


def _check(
    x: object,
    source_db: object,
    how: object,
    species: object,
    version: object,
    refresh: bool,
    on_error: object,
) -> tuple[list[Result], str]:
    """``check_id`` and the mode that answered, which ``report`` records."""
    if not isinstance(source_db, str):
        raise TypeError(
            f"source_db has to be a string, got {type(source_db).__name__}."
        )
    if not isinstance(how, str):
        raise TypeError(f"how has to be a string, got {type(how).__name__}.")
    if isinstance(x, (bytes, bytearray, Mapping)):
        raise TypeError(
            f"x has to be a string or an iterable of strings, got {type(x).__name__}."
        )
    if how not in _KNOWN_MODES:
        raise InvalidModeError(
            f"Invalid mode how={how!r}. Choose one of {', '.join(_KNOWN_MODES)}."
        )
    if on_error not in _ON_ERROR:
        raise ValueError(
            f"Invalid on_error={on_error!r}. Choose one of {', '.join(_ON_ERROR)}."
        )
    source = get_source(source_db)
    species = resolve_species(source, species)
    items = _input_items(x)
    mode, snapshot_version, snapshot = _resolve_mode(source_db, source, how, version)

    remote_out = None
    if mode == "remote":
        remote_out = remote_verdicts(source, items, species, refresh, on_error)
        result_version = _utc_stamp()
    else:
        result_version = snapshot_version

    # The offline answer for an input depends only on its string, so each unique
    # input is checked once and the answer fanned back out in input order.
    offline: dict[str, tuple] = {}
    results = []
    for idx, s in enumerate(items):
        version_out = result_version
        error = None
        if s is None:
            valid, normalized, suggestion, kind, reason = None, None, None, None, None
        elif remote_out is not None:
            valid, normalized, suggestion, kind, reason, fetched_at, error = remote_out[
                idx
            ]
            if fetched_at is not None:
                version_out = fetched_at
        else:
            verdict = offline.get(s)
            if verdict is None:
                if snapshot is not None:
                    verdict = cache_check(source, s, snapshot)
                else:
                    verdict = check_one(source, s, species)
                offline[s] = verdict
            valid, normalized, suggestion, kind, reason = verdict
        results.append(
            Result(
                input=s,
                valid=valid,
                normalized=normalized,
                suggestion=suggestion,
                suggestion_kind=kind,
                reason=reason,
                source_db=source_db,
                version=version_out,
                species=species,
                how=mode,
                error=error,
            )
        )
    return results, mode


def is_valid_id(
    x: str | Iterable[str],
    source_db: str,
    how: str = "pattern",
    species: str | int | None = None,
    version: str | None = None,
    refresh: bool = False,
    on_error: str = "raise",
) -> bool | None | list[bool | None]:
    """Return just the ``valid`` field of each result.

    Returns a single value for a scalar input, or a list of values for an
    iterable, matching the shape of ``x``. Each value is ``True`` (valid),
    ``False`` (invalid), or ``None``. ``None`` is a missing input (``None``, a
    float or numpy ``NaN``, pandas ``NA``, or a pyarrow null), or, under
    ``on_error="indeterminate"``, an id whose remote check could not complete. A
    missing input is deliberately not ``False``, so callers can tell "absent"
    from "present but wrong". The arguments are those of :func:`check_id`.
    """
    results = check_id(
        x,
        source_db,
        how=how,
        species=species,
        version=version,
        refresh=refresh,
        on_error=on_error,
    )
    if _is_scalar(x):
        return results[0].valid
    return [r.valid for r in results]
