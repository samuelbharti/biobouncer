"""Public entry points: check_id and is_valid_id."""

from __future__ import annotations

import math
import numbers
from collections.abc import Iterable, Mapping

from ._cache import (
    MissingVersionError,
    cache_check,
    default_cache_version,
    load_snapshot,
    missing_default_message,
    require_snapshot,
)
from ._pattern import check_one
from ._registry import get_source
from ._remote import _utc_stamp, remote_verdicts
from ._result import Result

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

    Args:
        x: A string or an iterable of strings (a list, a pandas, polars or
            pyarrow column). A data frame, a 2-D array, or a ``bytes`` element
            raises ``TypeError``. An integral float such as ``97490.0`` is
            checked as ``"97490"``.
        source_db: Source key, for example "mondo". See ``sources()``.
        how: Checking mode. "pattern" and "cache" run offline; "remote" checks
            live existence against the source API; "existence" uses a pinned
            snapshot when one is available for ``version``, otherwise falls back
            to "remote", and for a source with no resolver falls back to
            "pattern".
        species: Optional species context, echoed in the result.
        version: Optional version context. In cache mode it selects the snapshot
            and defaults to the latest installed one when omitted; in existence
            mode it selects a snapshot when available. Ignored in pattern mode.
        refresh: In remote checks, skip any cached response and refetch. Ignored
            by the offline modes.
        on_error: How a per-id remote failure is handled. "raise" (the default)
            lets the failure unwind the whole call. "indeterminate" leaves just
            that id ``valid=None`` with the reason in its ``error`` field and
            checks the rest of the batch, so one unreachable id does not lose the
            others. Ignored by the offline modes.

    Returns:
        A list of ``Result``, one per input, in the input order.
    """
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
    items = _input_items(x)

    # Resolve where verdicts come from. ``snapshot`` drives the offline path
    # (cache, or existence when a snapshot is available); ``remote_out`` drives
    # the live path (remote, or existence with no usable snapshot); neither means
    # pure pattern.
    snapshot = None
    remote_out = None
    result_version = None

    if how == "cache":
        if version is None:
            # Default to the latest installed snapshot so the caller does not
            # have to name a version. Only raise when nothing is installed.
            version = default_cache_version(source_db, source)
            if version is None:
                raise MissingVersionError(missing_default_message(source_db, source))
        else:
            version = str(version)
        snapshot = require_snapshot(source_db, version)
        result_version = version
    elif how == "remote":
        remote_out = remote_verdicts(source, items, species, refresh, on_error)
        result_version = _utc_stamp()
    elif how == "existence":
        # Cache-then-remote fallback: answer from a pinned snapshot when one is
        # available for the requested version, otherwise check live.
        if version is not None:
            version = str(version)
            snapshot = load_snapshot(source_db, version)
        if snapshot is not None:
            result_version = version
        elif source.remote:
            remote_out = remote_verdicts(source, items, species, refresh, on_error)
            result_version = _utc_stamp()
        # else: no snapshot and no resolver. Fall through to the pattern path
        # below, so existence degrades to a shape check instead of raising, which
        # honors existence mode's graceful-fallback story for pattern-only sources.

    # The offline verdict for an input depends only on its string, so each unique
    # input is checked once and the verdict fanned back out in input order.
    offline: dict[str, tuple[bool, str | None, str | None]] = {}
    results = []
    for idx, s in enumerate(items):
        version = result_version
        error = None
        if s is None:
            valid, normalized, suggestion = None, None, None
        elif remote_out is not None:
            valid, normalized, suggestion, fetched_at, error = remote_out[idx]
            if fetched_at is not None:
                version = fetched_at
        else:
            verdict = offline.get(s)
            if verdict is None:
                if snapshot is not None:
                    verdict = cache_check(source, s, snapshot)
                else:
                    verdict = check_one(source, s, species)
                offline[s] = verdict
            valid, normalized, suggestion = verdict
        results.append(
            Result(
                input=s,
                valid=valid,
                normalized=normalized,
                suggestion=suggestion,
                source_db=source_db,
                version=version,
                species=species,
                how=how,
                error=error,
            )
        )
    return results


def is_valid_id(
    x: str | Iterable[str],
    source_db: str,
    how: str = "pattern",
    species: str | int | None = None,
    version: str | None = None,
    refresh: bool = False,
) -> bool | None | list[bool | None]:
    """Return just the validity verdict.

    Returns a single verdict for a scalar input, or a list of verdicts for an
    iterable, matching the shape of ``x``. A verdict is ``True`` (valid),
    ``False`` (invalid), or ``None`` for a missing input (``None``, a float or
    numpy ``NaN``, pandas ``NA``, or a pyarrow null). A missing input is
    deliberately not ``False``, so callers can tell "absent" from "present but
    wrong".
    """
    results = check_id(
        x, source_db, how=how, species=species, version=version, refresh=refresh
    )
    if _is_scalar(x):
        return results[0].valid
    return [r.valid for r in results]
