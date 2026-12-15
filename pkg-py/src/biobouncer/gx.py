"""Great Expectations integration: a column-map expectation for identifiers.

This module requires Great Expectations, an optional dependency. Install it with
``pip install "biobouncer[gx]"``. The expectation checks each value with
:func:`biobouncer.check_id`, so its verdicts match the core API.

Example:
    >>> import pandas as pd
    >>> import great_expectations as gx
    >>> from biobouncer.gx import ExpectColumnValuesToBeValidId
    >>> context = gx.get_context(mode="ephemeral")
    >>> df = pd.DataFrame({"term": ["MONDO:0005148", "MONDO:0018076"]})
    >>> batch = (
    ...     context.data_sources.add_pandas("p")
    ...     .add_dataframe_asset("a")
    ...     .add_batch_definition_whole_dataframe("b")
    ...     .get_batch(batch_parameters={"dataframe": df})
    ... )
    >>> batch.validate(
    ...     ExpectColumnValuesToBeValidId(column="term", source_db="mondo")
    ... ).success
    True

``version`` is not an expectation argument, because Great Expectations reserves
that field name. With ``how="cache"``, the expectation reads the source's pinned
default snapshot, else the newest snapshot pulled with :func:`biobouncer.pull`,
so run ``pull()`` first for a source that has neither. The bundled ``sample``
snapshots are reachable only through the core API.
"""

from __future__ import annotations

from ._deps import MissingDependencyError

try:
    import pandas as pd
    from great_expectations.execution_engine import PandasExecutionEngine
    from great_expectations.expectations.expectation import ColumnMapExpectation
    from great_expectations.expectations.metrics.map_metric_provider import (
        ColumnMapMetricProvider,
        column_condition_partial,
    )
except ModuleNotFoundError as exc:  # pragma: no cover - optional dependency
    raise MissingDependencyError("great_expectations", "gx") from exc

from ._result import passes
from .core import check_id


class ColumnValuesBiobouncerValid(ColumnMapMetricProvider):
    """Column-map metric: is each value a valid identifier for the source?"""

    condition_metric_name = "column_values.biobouncer_valid"
    condition_value_keys = ("source_db", "how", "species", "on_error", "refresh")

    @column_condition_partial(engine=PandasExecutionEngine)
    def _pandas(  # noqa: N805
        cls,
        column,
        source_db,
        how="pattern",
        species=None,
        on_error="raise",
        refresh=False,
        **kwargs,
    ):
        results = check_id(
            list(column),
            source_db=source_db,
            how=how,
            species=species,
            on_error=on_error,
            refresh=refresh,
        )
        return pd.Series([passes(r) for r in results], index=column.index)


class ExpectColumnValuesToBeValidId(ColumnMapExpectation):
    """Expect each value in a column to be a valid identifier for a source.

    Configure it with ``source_db`` (the source key, for example ``"mondo"``) and
    ``how`` (the checking mode: ``"pattern"`` and ``"cache"`` are offline while
    ``"remote"`` checks live existence), plus an optional ``species`` for
    species-aware sources, ``on_error`` and ``refresh`` as in
    :func:`biobouncer.check_id`, and the usual Great Expectations ``mostly``
    tolerance, a fraction in [0, 1]. Under ``on_error="indeterminate"`` an id
    whose remote check could not complete counts as unexpected, so an unchecked
    value never passes. Cache mode reads the pinned default or the newest pulled
    snapshot, as described in the module docstring.
    """

    map_metric = "column_values.biobouncer_valid"
    success_keys = ("source_db", "how", "species", "on_error", "refresh", "mostly")

    source_db: str
    how: str = "pattern"
    species: str | int | None = None
    on_error: str = "raise"
    refresh: bool = False
