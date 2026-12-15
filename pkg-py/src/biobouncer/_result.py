"""The result record returned for each checked identifier."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    """The result for one input, with enough context to be self-describing.

    Attributes:
        input: The original value, or None for a missing input.
        valid: Whether the input passed the check, or None for a missing input.
        normalized: Canonical form when valid, else None. It keeps the form
            given, except that a one-letter HGVS protein description is given
            in three-letter codes.
        suggestion: Best-effort correction when invalid but mappable, else None.
        suggestion_kind: Where the suggestion came from, None exactly when
            ``suggestion`` is None. ``"format"``: the same id written
            differently (case, zero padding, prefix spelling, surrounding
            whitespace, an underscore or IRI form). ``"replaced"``: the successor
            of a retired or merged id. ``"alias"``: the approved symbol for an
            alias. ``"nearest"``: an edit-distance guess, which
            ``Report.repair()`` applies only with ``fuzzy=True``.
        reason: Why the input is invalid, None when ``valid`` is not False. One
            code per invalid input; when several apply, the first listed wins.
            ``"wrong_prefix"``: a CURIE of another source, such as
            ``GO:0006915`` checked against ``mondo`` (CURIE sources only).
            ``"malformed"``: not the source's shape, including surrounding
            whitespace, an empty value, and anything a ``"format"`` suggestion
            fixes. ``"species_mismatch"``: a well-formed id of another species
            than the one asked for. ``"not_current"``: known to the source but
            not a current id (retired, obsolete, merged, secondary, withdrawn,
            or a previous or alias symbol). ``"not_found"``: well formed, but
            absent from the snapshot or the source; a ``"nearest"`` guess keeps
            this reason.
        source_db: The source the check ran against.
        version: Snapshot or release used. None for pattern mode.
        species: The canonical species name from the source's species map, or
            None when no species was given or the source does not check species.
        how: The mode that answered: "pattern", "cache", or "remote". Existence
            mode reports the mode it used, never "existence".
        error: Why the value could not be checked, else None. Set only for an
            indeterminate result (``valid is None`` with a non-None ``error``),
            which a remote failure under ``on_error="indeterminate"`` produces. A
            missing input is ``valid is None`` with ``error is None``.
    """

    input: str | None
    valid: bool | None
    normalized: str | None
    suggestion: str | None
    suggestion_kind: str | None
    reason: str | None
    source_db: str
    version: str | None
    species: str | None
    how: str
    error: str | None = None


def failure_message(result: Result) -> str | None:
    """The adapter message for a result that does not pass, or None if it passes.

    An invalid id reads ``'MLL' is not a valid hgnc id; did you mean KMT2A?``,
    without the second clause when there is no suggestion. An id whose remote
    check could not complete reads ``'X' could not be checked against <source>:
    <error>``. A valid or missing value has no message. R and JavaScript build
    the same text.
    """
    if result.valid is False:
        message = f"'{result.input}' is not a valid {result.source_db} id"
        if result.suggestion is not None:
            message += f"; did you mean {result.suggestion}?"
        return message
    if result.valid is None and result.error is not None:
        return (
            f"'{result.input}' could not be checked against {result.source_db}: "
            f"{result.error}"
        )
    return None


def passes(result: Result) -> bool:
    """Whether an adapter lets this value through: valid, or missing.

    A missing value is left to column nullability. An invalid value fails, and so
    does an id whose remote check could not complete, so an unchecked value is
    never passed silently.
    """
    return result.valid is True or (result.valid is None and result.error is None)
