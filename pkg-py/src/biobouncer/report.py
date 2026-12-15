"""Validate a whole column, then report or repair it in one call.

``report()`` is the recommended entry point for the "clean my column" job. It runs
:func:`check_id` over a column and returns a :class:`Report` you can turn into a
data frame, count, or use to substitute the fixable values. It builds on narwhals,
so the frame it returns is pandas, polars, or pyarrow to match the column you
passed. Pure-Python callers can pass a list and read ``Report.results`` with no
data-frame dependency at all.

To enforce validity inside a framework (pandera, Great Expectations, pydantic),
use the adapters instead; ``report`` is for inspecting and cleaning.
"""

from __future__ import annotations

from typing import Any

from ._deps import MissingDependencyError
from ._result import Result
from .core import _check, reject_table
from .schema import is_repairable, summarize

# The per-row columns of the report frame: the result fields that vary within one
# column checked against one source (source_db, version, species, how are
# constant, so they live on the Report, not in every row).
_FRAME_COLUMNS = (
    "input",
    "valid",
    "normalized",
    "suggestion",
    "suggestion_kind",
    "reason",
    "error",
)


def _require_narwhals():
    try:
        import narwhals as nw
    except ModuleNotFoundError as exc:  # pragma: no cover - optional dependency
        raise MissingDependencyError("narwhals", "narwhals") from exc
    return nw


def _read_column(column) -> tuple[list, object, str, object]:
    """Return ``(values, backend, name, index)`` for a column.

    A plain list or tuple stays pure Python, with ``backend`` and ``index``
    ``None``. Any other object is read through narwhals as a native series, so
    the report can rebuild a series on the same backend (pandas, polars, or
    pyarrow) and, for a pandas-like series, with the same index. A data frame or
    a 2-D array raises ``TypeError``: a report covers one column.
    """
    reject_table(column)
    if isinstance(column, (list, tuple)):
        return list(column), None, "input", None
    nw = _require_narwhals()
    try:
        series = nw.from_native(column, series_only=True)
    except TypeError:
        # Not a native series narwhals recognizes; treat it as a plain iterable.
        return list(column), None, "input", None
    return (
        series.to_list(),
        nw.get_native_namespace(series),
        series.name or "input",
        nw.maybe_get_index(series),
    )


def _repaired_value(result: Result, fuzzy: bool):
    """The repaired value for one result.

    Substitute only an invalid value whose suggestion repair applies (see
    ``is_repairable``). A valid value, an invalid value with no suggestion or
    with an edit-distance guess (unless ``fuzzy``), and a missing value are all
    left untouched.
    """
    if is_repairable(result, fuzzy):
        return result.suggestion
    return result.input


class Report:
    """The outcome of checking a whole column, ready to inspect or repair.

    Attributes:
        results: One :class:`Result` per input, in order. Always available, with
            no data-frame dependency.
        source_db: The source the column was checked against.
        how: The mode that answered: "pattern", "cache", or "remote". A report
            run in existence mode records the mode existence mode used.
    """

    def __init__(self, results, source_db, how, backend=None, name="input", index=None):
        self.results = results
        self.source_db = source_db
        self.how = how
        self._backend = backend
        self._name = name
        self._index = index

    def __len__(self) -> int:
        return len(self.results)

    @property
    def summary(self) -> dict:
        """Counts: total, valid, invalid, repairable, missing, indeterminate."""
        return summarize(self.results)

    def to_frame(self, backend=None):
        """Return a native data frame of the per-row verdicts.

        The frame has the columns ``input``, ``valid``, ``normalized``,
        ``suggestion``, ``suggestion_kind``, ``reason`` (why an invalid value is
        invalid, see :class:`Result`), and ``error`` (why a remote check was
        left indeterminate, else null). It comes back on the same backend as the
        column passed to ``report`` (pandas, polars, or pyarrow); a report built
        from a plain list defaults to pandas. Pass ``backend`` to force one.
        Requires narwhals.
        """
        nw = _require_narwhals()
        target = backend if backend is not None else self._backend
        if target is None:
            target = "pandas"
        data = {
            column: [getattr(r, column) for r in self.results]
            for column in _FRAME_COLUMNS
        }
        return nw.from_dict(data, backend=target).to_native()

    def repair(self, fuzzy: bool = False):
        """Return the column with every fixable value substituted.

        An invalid value is replaced by its suggestion when the suggestion kind
        is ``"format"``, ``"replaced"``, or ``"alias"``. A ``"nearest"``
        suggestion is an edit-distance guess, so it is applied only with
        ``fuzzy=True``. Valid values, invalid values with no suggestion, and
        missing values are left as they were, so the result is the same length
        and order as the input. A report built from a native series returns a
        native series on the same backend, and a pandas series keeps its index,
        so ``df["gene"] = report(df["gene"], ...).repair()`` lines up row for
        row. One built from a list returns a list.

        Args:
            fuzzy: Also apply ``"nearest"`` suggestions. Off by default, so a
                guess such as ``BRCA3`` to ``BRCA1`` never changes data unless
                asked for.
        """
        repaired = [_repaired_value(r, fuzzy) for r in self.results]
        if self._backend is None:
            return repaired
        nw = _require_narwhals()
        series = nw.new_series(self._name, repaired, backend=self._backend)
        if self._index is not None:
            series = nw.maybe_set_index(series, index=self._index)
        return series.to_native()

    def __repr__(self) -> str:
        counts = self.summary
        unmappable = counts["invalid"] - counts["repairable"]
        parts = [
            f"{counts['valid']} valid",
            f"{counts['repairable']} repairable",
            f"{unmappable} invalid",
            f"{counts['missing']} missing",
        ]
        if counts["indeterminate"]:
            parts.append(f"{counts['indeterminate']} indeterminate")
        return (
            f"<biobouncer report on {self.source_db!r} ({self.how} mode): "
            f"{', '.join(parts)} of {counts['total']}>"
        )


def report(
    column: Any,
    source_db: str,
    how: str = "pattern",
    species: str | int | None = None,
    version: str | None = None,
    refresh: bool = False,
    on_error: str = "raise",
) -> Report:
    """Check a whole column and return a :class:`Report`.

    Args:
        column: A list of ids, or a pandas, polars, or pyarrow series.
        source_db: Source key, for example ``"hgnc"``. See ``sources()``.
        how: Checking mode, as in :func:`check_id`.
        species: Optional species, as in :func:`check_id`.
        version: Snapshot version, as in :func:`check_id`. In cache mode it
            defaults to the pinned or newest installed snapshot that is not the
            bundled ``sample``.
        refresh: In remote checks, skip any cached response and refetch.
        on_error: How a per-id remote failure is handled, as in
            :func:`check_id`. Pass ``"indeterminate"`` so an unreachable id lands
            in the report as indeterminate instead of failing the whole column.

    Returns:
        A :class:`Report`. Use ``.to_frame()`` for a data frame of verdicts,
        ``.repair()`` to substitute the fixable values, ``.summary`` for counts,
        or ``.results`` for the raw list.
    """
    values, backend, name, index = _read_column(column)
    results, mode = _check(values, source_db, how, species, version, refresh, on_error)
    return Report(
        results, source_db=source_db, how=mode, backend=backend, name=name, index=index
    )
