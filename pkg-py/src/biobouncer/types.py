"""pydantic integration: a validating string type for biological identifiers.

This module requires pydantic, an optional dependency. Install it with
``pip install biobouncer[adapters]``. The type checks each value with
:func:`biobouncer.check_id`, so its verdicts match the core API.

Example:
    >>> from pydantic import BaseModel
    >>> from biobouncer.types import Id
    >>> MondoId = Id("mondo")
    >>> class Row(BaseModel):
    ...     term: MondoId
    >>> Row(term="MONDO:0005148").term
    'MONDO:0005148'
"""

from __future__ import annotations

from typing import Annotated

from ._deps import MissingDependencyError

try:
    from pydantic import AfterValidator
except ModuleNotFoundError as exc:  # pragma: no cover - optional dependency
    raise MissingDependencyError("pydantic", "adapters") from exc

from ._result import failure_message
from .core import check_id


def Id(
    source_db: str,
    how: str = "pattern",
    species=None,
    version=None,
    on_error: str = "raise",
    refresh: bool = False,
):
    """Return a pydantic string type that validates a biological identifier.

    Use the returned type as a field annotation, most readably through an alias::

        MondoId = Id("mondo")


        class Row(BaseModel):
            term: MondoId

    A value that is not valid for ``source_db`` raises a pydantic
    ``ValidationError`` whose message names the suggestion when there is one:
    ``'MLL' is not a valid hgnc id; did you mean KMT2A?``. The arguments are
    those of :func:`biobouncer.check_id`. Under ``on_error="indeterminate"`` an
    id whose remote check could not complete also fails, with the message
    ``'X' could not be checked against <source>: <reason>``, so an unchecked
    value never passes.
    """

    def _check(value: str) -> str:
        result = check_id(
            value,
            source_db,
            how=how,
            species=species,
            version=version,
            refresh=refresh,
            on_error=on_error,
        )[0]
        message = failure_message(result)
        if message is not None:
            raise ValueError(message)
        return value

    return Annotated[str, AfterValidator(_check)]
