"""Generate a synthetic, labeled column of identifiers for any source.

``synthesize`` builds a small "messy column" for a source: a mix of well-formed
ids, repairable ids (a wrong-case or unpadded form that suggests a valid one, or a
retired id that maps to a successor), hard-invalid ids, and missing cells. Every
value is labeled by running the checker itself, so the labels are always correct
and match what R's ``synthesize_ids`` and the JavaScript ``synthesize`` produce
for the same source.

It works in ``pattern`` mode (the shape) for any source, and in ``cache`` mode (the
snapshot) for a source that ships one. It is useful for exercising a validation
pipeline (feed the column to ``report``, ``repair``, or an adapter) and for
teaching, without hand-writing test data. The generation is deterministic and
offline: the same arguments always produce the same column, in every package.
"""

from __future__ import annotations

import numbers
import re

from ._cache import require_snapshot
from ._registry import Source, get_source
from .core import check_id
from .schema import is_repairable

_DIGIT_RUN = re.compile("[0-9]+")

# The four disjoint categories a cell can fall into, in the order they are woven
# into the returned column.
_CATEGORIES = ("valid", "repairable", "invalid", "missing")

# Characters guaranteed to be outside every source pattern, used to turn a valid
# id into a hard invalid (one that neither matches nor is suggestible).
_BREAKERS = ("!", " x", "##")

# A large offset added to an id's digit run to reach a well-formed id that is not
# in any small sample snapshot (for a cache-mode hard invalid).
_ABSENT_OFFSET = 9_000_000


def _increment_last_digit_run(s: str, delta: int) -> str | None:
    """Return ``s`` with its last run of digits increased by ``delta``.

    The run keeps its original width by zero-padding, so ``MONDO:0005148`` with
    ``delta=1`` becomes ``MONDO:0005149``. Returns ``None`` when there is no digit
    run (for example an InChIKey) or the result would go negative.
    """
    runs = list(_DIGIT_RUN.finditer(s))
    if not runs:
        return None
    run = runs[-1]
    value = int(run.group()) + delta
    if value < 0:
        return None
    replacement = str(value).zfill(len(run.group()))
    return s[: run.start()] + replacement + s[run.end() :]


def _valid_values(source: Source, n: int, seed: int) -> list[str]:
    """Up to ``n`` well-formed ids: the example plus deterministic increments."""
    values = [source.example]
    for i in range(1, n):
        candidate = _increment_last_digit_run(source.example, i + seed)
        if candidate is not None and candidate not in values:
            values.append(candidate)
    return values


def _repairable_values(source: Source) -> list[str]:
    """Denormalized forms of the example that should suggest a valid id.

    Inverts the pattern-mode suggestion rules: for a CURIE source, lowercase the
    prefix and (when the local part is zero-padded) drop the padding; for a
    ``normalize`` source, flip the case. Empty for a source with neither, which
    has no such repairable form.
    """
    example = source.example
    candidates: list[str] = []
    if source.curie:
        head, sep, local = example.partition(":")
        if sep and head.lower() != head:
            candidates.append(f"{head.lower()}:{local}")
        if source.curie.get("pad_to") and local.isdigit():
            stripped = local.lstrip("0") or "0"
            if stripped != local:
                candidates.append(f"{head}:{stripped}")
        return candidates

    norm = source.normalize
    case = norm.get("case") if norm else None
    if case == "upper" and example.lower() != example:
        candidates.append(example.lower())
    elif case == "lower" and example.upper() != example:
        candidates.append(example.upper())
    return candidates


def _invalid_values(source: Source, n: int) -> list[str]:
    """Up to ``n`` hard-invalid ids: the example with a breaker appended."""
    return [f"{source.example}{breaker}" for breaker in _BREAKERS[:n]]


def _wellformed_absent(source: Source) -> str | None:
    """A well-formed id not in any small snapshot: the example, digits bumped up."""
    return _increment_last_digit_run(source.example, _ABSENT_OFFSET)


def _categorize(result) -> str:
    """The category of one result.

    Repairable matches ``Report.repair()``: an edit-distance guess (kind
    ``"nearest"``) is not applied by default, so its input counts as invalid.
    """
    if result.valid is True:
        return "valid"
    if result.valid is None:
        return "missing"
    if is_repairable(result):
        return "repairable"
    return "invalid"


def _row(source_db: str, value, how: str, version: str | None) -> dict:
    result = check_id([value], source_db, how=how, version=version)[0]
    return {
        "input": result.input,
        "category": _categorize(result),
        "valid": result.valid,
        "normalized": result.normalized,
        "suggestion": result.suggestion,
        "suggestion_kind": result.suggestion_kind,
        "reason": result.reason,
    }


def _rows_for(
    source_db: str, values, target: str, limit: int, how: str, version: str | None
) -> list[dict]:
    """Label ``values`` and keep up to ``limit`` that land in ``target``.

    The loop stops before labeling once ``limit`` rows are kept, so a limit of
    zero gives no rows.
    """
    rows: list[dict] = []
    seen = set()
    for value in values:
        if len(rows) >= limit:
            break
        if value in seen:
            continue
        seen.add(value)
        row = _row(source_db, value, how, version)
        if row["category"] == target:
            rows.append(row)
    return rows


def _missing_rows(source_db: str, count: int, how: str, version: str | None):
    """Exactly ``count`` missing rows. They are all alike, so none is deduplicated."""
    if count == 0:
        return []
    row = _row(source_db, None, how, version)
    return [dict(row) for _ in range(count)]


def _interleave(buckets: dict[str, list[dict]]) -> list[dict]:
    """Weave the category buckets together so the column reads as mixed."""
    ordered = [buckets[category] for category in _CATEGORIES]
    out: list[dict] = []
    depth = max((len(bucket) for bucket in ordered), default=0)
    for i in range(depth):
        for bucket in ordered:
            if i < len(bucket):
                out.append(bucket[i])
    return out


_SYNTH_MODES = ("pattern", "cache")


def _check_count(name: str, value) -> int:
    """Return ``value`` when it is a non-negative integer, else raise ``ValueError``."""
    if isinstance(value, bool) or not isinstance(value, numbers.Integral) or value < 0:
        raise ValueError(f"{name} has to be a non-negative integer, got {value!r}.")
    return int(value)


def synthesize(
    source_db: str,
    how: str = "pattern",
    version: str | None = None,
    n_valid: int = 2,
    n_repairable: int = 1,
    n_invalid: int = 1,
    missing: int = 1,
    seed: int = 0,
) -> list[dict]:
    """Build a synthetic, labeled column of ids for one source.

    Args:
        source_db: Source key, for example ``"mondo"``. See ``sources()``.
        how: Checking mode to label against. ``"pattern"`` (the shape, any source)
            or ``"cache"`` (the snapshot; only for a source that ships one). Any
            other mode raises ``ValueError``, so generation never uses the
            network.
        version: In cache mode, the snapshot version. Defaults to ``"sample"``.
        n_valid: How many well-formed / in-snapshot ids to include.
        n_repairable: How many repairable ids (a wrong-case or unpadded form that
            suggests a valid id, or in cache mode a retired id that maps to a
            successor). Sources with no such form yield none.
        n_invalid: How many hard-invalid ids.
        missing: How many missing cells (``None``). Each count is a
            non-negative integer; anything else raises ``ValueError``. A
            category never holds more rows than its count, and ``missing=k``
            gives exactly ``k`` missing rows.
        seed: Shifts the numeric variants, for a different but still deterministic
            column (pattern mode).

    Returns:
        A list of row dicts, woven so the categories are interleaved. Each row has
        ``input``, ``category`` (``"valid"``, ``"repairable"``, ``"invalid"``, or
        ``"missing"``), and the ``valid``, ``normalized``, ``suggestion``,
        ``suggestion_kind``, and ``reason`` the checker returned for that input. A
        ``"repairable"`` row is one ``Report.repair()`` fixes by default, so an
        input whose only suggestion is an edit-distance guess is
        ``"invalid"``. Categories a source cannot produce are absent.
    """
    if how not in _SYNTH_MODES:
        raise ValueError(
            f"synthesize() labels with how='pattern' or how='cache', got {how!r}."
        )
    n_valid = _check_count("n_valid", n_valid)
    n_repairable = _check_count("n_repairable", n_repairable)
    n_invalid = _check_count("n_invalid", n_invalid)
    missing = _check_count("missing", missing)
    source = get_source(source_db)
    if how == "cache":
        version = version or "sample"
        snapshot = require_snapshot(source_db, version)
        ids = sorted(snapshot.ids)
        retired = snapshot.retired
        valid_values = ids[:n_valid]
        repairable_values = sorted(retired) + _repairable_values(source)
        absent = _wellformed_absent(source)
        invalid_values = [absent] if absent is not None else []
    else:
        valid_values = _valid_values(source, n_valid, seed)
        repairable_values = _repairable_values(source)
        invalid_values = _invalid_values(source, len(_BREAKERS))

    buckets = {
        "valid": _rows_for(source_db, valid_values, "valid", n_valid, how, version),
        "repairable": _rows_for(
            source_db, repairable_values, "repairable", n_repairable, how, version
        ),
        "invalid": _rows_for(
            source_db, invalid_values, "invalid", n_invalid, how, version
        ),
        "missing": _missing_rows(source_db, missing, how, version),
    }
    return _interleave(buckets)
