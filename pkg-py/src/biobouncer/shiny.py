"""Shiny for Python integration: a validation rule for identifier inputs.

The rule is a plain function, so this module needs no extra dependency. It is
built for ``shiny_validate``, whose ``InputValidator.add_rule()`` calls a rule
with the input's value and shows the string it returns under the input, or
nothing when it returns ``None``. It calls :func:`biobouncer.check_id`, so
its verdicts match the core API.

Example:
    >>> from biobouncer.shiny import id_rule
    >>> rule = id_rule("mondo")
    >>> rule("MONDO:0005148") is None
    True
    >>> rule("mondo:5148")
    "'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148?"
"""

from __future__ import annotations

from collections.abc import Callable

from ._result import failure_message
from .core import check_id


def _is_empty(value: object) -> bool:
    """Whether an input value holds nothing to check: None or an empty string.

    A string of only whitespace is not empty. biobouncer counts it as invalid,
    and ``check.required()`` counts it as filled in, so the rule has to fail it.
    """
    return value is None or (isinstance(value, str) and value == "")


def id_rule(
    source_db: str,
    how: str = "pattern",
    species=None,
    version=None,
    message: str | None = None,
    on_error: str = "raise",
    refresh: bool = False,
) -> Callable[[object], str | None]:
    """Return a Shiny validation rule that checks an input holds a valid id.

    Add the rule to a ``shiny_validate.InputValidator``::

        iv = InputValidator()
        iv.add_rule("disease", check.required())
        iv.add_rule("disease", id_rule("mondo"))
        iv.enable()

    The rule returns ``None`` for a valid id and a message for an invalid one,
    and the message names the suggestion when there is one: ``'mondo:5148' is
    not a valid mondo id; did you mean MONDO:0005148?``. Pass ``message`` to
    show a fixed text instead. An empty input (``None`` or an empty string)
    returns ``None``, so ``check.required()`` decides whether a value is
    needed. A string of only whitespace fails like any other invalid value,
    because ``check.required()`` counts it as filled in.

    A list or tuple, the value of a multiple-choice input, is checked element
    by element, skipping ``None`` and empty strings, and the message names the
    first value that fails. An empty list or tuple returns ``None``. The other
    arguments are those of :func:`biobouncer.check_id`. Under
    ``on_error="indeterminate"`` an id whose remote check could not complete
    also fails, with the message ``'X' could not be checked against <source>:
    <reason>``, so an unchecked value never passes. Under the default
    ``on_error="raise"`` the remote error propagates out of the rule.
    """
    if message is not None and not isinstance(message, str):
        raise TypeError(f"message has to be a string, got {type(message).__name__}.")

    def rule(value: object) -> str | None:
        values = list(value) if isinstance(value, (list, tuple)) else [value]
        values = [v for v in values if not _is_empty(v)]
        if not values:
            return None
        results = check_id(
            values,
            source_db,
            how=how,
            species=species,
            version=version,
            refresh=refresh,
            on_error=on_error,
        )
        for result in results:
            failure = failure_message(result)
            if failure is not None:
                return failure if message is None else message
        return None

    return rule
