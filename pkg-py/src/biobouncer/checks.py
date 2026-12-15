"""pandera integration: a Check for validating a column of identifiers.

This module requires pandera, an optional dependency. Install it with
``pip install biobouncer[adapters]``. The check calls
:func:`biobouncer.check_id`, so its verdicts match the core API.

Example:
    >>> import pandas as pd
    >>> import pandera.pandas as pa
    >>> from biobouncer.checks import is_id
    >>> schema = pa.DataFrameSchema({"term": pa.Column(str, is_id("mondo"))})
    >>> df = pd.DataFrame({"term": ["MONDO:0005148", "MONDO:0018076"]})
    >>> list(schema.validate(df)["term"])
    ['MONDO:0005148', 'MONDO:0018076']
"""

from __future__ import annotations

from ._deps import MissingDependencyError

try:
    import pandas as pd

    try:  # pandera >= 0.20 moved the pandas backend under its own namespace.
        from pandera.pandas import Check
    except ImportError:  # pragma: no cover - older pandera
        from pandera import Check
except ModuleNotFoundError as exc:  # pragma: no cover - optional dependency
    raise MissingDependencyError("pandera", "adapters") from exc

from ._result import failure_message, passes
from .core import check_id


class _IdCheck(Check):
    """A pandera ``Check`` whose error text comes from the last run.

    pandera copies a column's checks when it builds a schema, so an error set
    during a run would land on a copy that pandera never reads. This check
    returns itself from ``copy`` and ``deepcopy``, which keeps one error for the
    schema and every copy of it. Its text form is the error alone: pandera reads
    the error out of ``<Check name: error>`` and stops at the first ``>``, which
    would cut an HGVS id such as ``NM_000546.6:c.743G>A`` in half.
    """

    @classmethod
    def get_backend(cls, check_obj):
        # pandera registers its backends for Check itself, not for subclasses.
        return Check.get_backend(check_obj)

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __str__(self) -> str:
        return self.error if self.error is not None else repr(self)


def is_id(
    source_db: str,
    how: str = "pattern",
    species=None,
    version=None,
    on_error: str = "raise",
    refresh: bool = False,
    **kwargs,
):
    """Return a pandera ``Check`` that validates a column of identifiers.

    Use it as a column check in a schema::

        schema = pa.DataFrameSchema({"term": pa.Column(str, is_id("mondo"))})

    The check is vectorized: it hands the whole column to
    :func:`biobouncer.check_id` and flags each value that is not valid for
    ``source_db``. The arguments are those of :func:`biobouncer.check_id`. Under
    ``on_error="indeterminate"`` an id whose remote check could not complete is
    flagged too, so an unchecked value never passes. A missing cell is left to
    the column's ``nullable`` setting.

    When values fail, the check's error message names each distinct one, as a
    sentence, with its suggestion when there is one: ``'MLL' is not a valid hgnc
    id; did you mean KMT2A?``. Pass ``error`` to use a fixed message instead. Any
    extra keyword arguments are passed through to ``pandera.Check`` (for example
    ``name`` or ``raise_warning``).

    Give each column its own check. A check object shared by two columns keeps
    one message, so a lazy error summary shows the last column's message for
    both.
    """
    fixed_error = "error" in kwargs

    def _check(series: pd.Series) -> pd.Series:
        results = check_id(
            list(series),
            source_db,
            how=how,
            species=species,
            version=version,
            refresh=refresh,
            on_error=on_error,
        )
        # A missing cell stays None, as is_valid_id gives it; any other value is
        # True only when it passes.
        verdicts = [
            None if r.valid is None and r.error is None else passes(r) for r in results
        ]
        messages = dict.fromkeys(
            m for m in (failure_message(r) for r in results) if m is not None
        )
        if messages and not fixed_error:
            # pandera reads the check's error when it formats the failure, which
            # happens after this function returns. The sentences sit on one line
            # because pandera drops line breaks from its lazy error summary.
            check.error = " ".join(m if m.endswith("?") else m + "." for m in messages)
        return pd.Series(verdicts, index=series.index)

    kwargs.setdefault("error", f"value is not a valid {source_db} id")
    check = _IdCheck(_check, **kwargs)
    return check
