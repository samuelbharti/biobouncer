"""The shared check for one conformance case, used by the offline and remote runners.

The case format is described in shared/corpus/README.md.
"""

import warnings

import pytest

import biobouncer

# The language-neutral names a case uses for an expected error or warning.
ERRORS = {
    "unknown_species": biobouncer.UnknownSpeciesError,
    "missing_snapshot": biobouncer.MissingSnapshotError,
    "remote_error": biobouncer.RemoteError,
}
WARNINGS = {"species_ignored": biobouncer.SpeciesIgnoredWarning}


def assert_case(case, **extra):
    """Check one corpus case: the verdict fields, and any optional expectations.

    ``expect.raises`` names an error the call raises instead of returning.
    ``expect.warning`` names a warning the call gives exactly once. ``how``,
    ``species``, and ``version`` in ``expect`` are compared with the result when
    present. ``suggestion_kind`` and ``reason`` are always compared; absent
    means None.
    """
    expect = case["expect"]
    kwargs = {
        "source_db": case["source_db"],
        "how": case["how"],
        "species": case.get("species"),
        "version": case.get("version"),
        **extra,
    }
    if "raises" in expect:
        with pytest.raises(ERRORS[expect["raises"]]):
            biobouncer.check_id(case["input"], **kwargs)
        return
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = biobouncer.check_id(case["input"], **kwargs)[0]
    ours = [w for w in caught if issubclass(w.category, tuple(WARNINGS.values()))]
    if "warning" in expect:
        assert [w.category for w in ours] == [WARNINGS[expect["warning"]]]
    else:
        assert ours == []
    assert result.valid == expect["valid"]
    assert result.normalized == expect.get("normalized")
    assert result.suggestion == expect.get("suggestion")
    assert result.suggestion_kind == expect.get("suggestion_kind")
    assert result.reason == expect.get("reason")
    for key in ("how", "species", "version"):
        if key in expect:
            assert getattr(result, key) == expect[key]
    return result
