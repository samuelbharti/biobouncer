"""The synthetic column generator: correctness, determinism, and fixture parity."""

import json
from importlib.resources import files

import pytest

import biobouncer as bb
from biobouncer.core import check_id

_COLUMNS = files("biobouncer") / "_data" / "fixtures" / "columns"
_SOURCES = sorted(bb.sources())
_CACHE_SOURCES = sorted(
    row["key"] for row in bb.source_info() if "cache" in row["modes"]
)

# The only sources with no pattern-mode repairable form (no curie or normalize).
_NO_REPAIRABLE = {"ec", "hgnc", "hgvs"}


@pytest.fixture(autouse=True)
def _bundled_cache(tmp_path, monkeypatch):
    # Force cache mode to the bundled sample snapshots, as the fixtures were built.
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))


def _category(result) -> str:
    if result.valid is True:
        return "valid"
    if result.valid is None:
        return "missing"
    # Repairable is what repair() applies by default: not an edit-distance guess.
    if result.suggestion is not None and result.suggestion_kind != "nearest":
        return "repairable"
    return "invalid"


def _fixture_rows(source_db):
    path = _COLUMNS / f"{source_db}.cases.jsonl"
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.mark.parametrize("source_db", _SOURCES)
def test_synthesize_is_deterministic(source_db):
    assert bb.synthesize(source_db) == bb.synthesize(source_db)


@pytest.mark.parametrize("source_db", _SOURCES)
def test_labels_are_self_consistent(source_db):
    # Every row's category and verdict fields match a fresh pattern check.
    for row in bb.synthesize(source_db):
        result = check_id([row["input"]], source_db, how="pattern")[0]
        assert row["category"] == _category(result)
        assert row["valid"] == result.valid
        assert row["normalized"] == result.normalized
        assert row["suggestion"] == result.suggestion
        assert row["suggestion_kind"] == result.suggestion_kind
        assert row["reason"] == result.reason


@pytest.mark.parametrize("source_db", _SOURCES)
def test_covers_expected_categories(source_db):
    categories = {row["category"] for row in bb.synthesize(source_db)}
    assert {"valid", "invalid", "missing"} <= categories
    if source_db in _NO_REPAIRABLE:
        assert "repairable" not in categories
    else:
        assert "repairable" in categories


@pytest.mark.parametrize("source_db", _SOURCES)
def test_reproduces_committed_fixture(source_db):
    # The generator is the source of truth for the committed fixtures; this is the
    # cross-language parity + freshness gate (R reproduces the same files).
    produced = [
        {
            "input": row["input"],
            "source_db": source_db,
            "how": "pattern",
            "category": row["category"],
            "expect": {
                "valid": row["valid"],
                "normalized": row["normalized"],
                "suggestion": row["suggestion"],
                "suggestion_kind": row["suggestion_kind"],
                "reason": row["reason"],
            },
        }
        for row in bb.synthesize(source_db)
    ]
    assert produced == _fixture_rows(source_db)


def test_unknown_source_raises():
    with pytest.raises(bb.UnknownSourceError):
        bb.synthesize("not_a_source")


def _cache_fixture_rows(source_db):
    path = _COLUMNS / f"{source_db}.cache.jsonl"
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.mark.parametrize("source_db", _CACHE_SOURCES)
def test_cache_synthesize_is_deterministic(source_db):
    assert bb.synthesize(source_db, how="cache") == bb.synthesize(
        source_db, how="cache"
    )


@pytest.mark.parametrize("source_db", _CACHE_SOURCES)
def test_cache_covers_all_categories(source_db):
    categories = {row["category"] for row in bb.synthesize(source_db, how="cache")}
    assert categories == {"valid", "repairable", "invalid", "missing"}


@pytest.mark.parametrize("source_db", _CACHE_SOURCES)
def test_cache_labels_are_self_consistent(source_db):
    for row in bb.synthesize(source_db, how="cache", version="sample"):
        result = check_id([row["input"]], source_db, how="cache", version="sample")[0]
        assert row["category"] == _category(result)
        assert row["valid"] == result.valid
        assert row["suggestion"] == result.suggestion
        assert row["suggestion_kind"] == result.suggestion_kind
        assert row["reason"] == result.reason


@pytest.mark.parametrize("source_db", _CACHE_SOURCES)
def test_cache_reproduces_committed_fixture(source_db):
    produced = [
        {
            "input": row["input"],
            "source_db": source_db,
            "how": "cache",
            "version": "sample",
            "category": row["category"],
            "expect": {
                "valid": row["valid"],
                "normalized": row["normalized"],
                "suggestion": row["suggestion"],
                "suggestion_kind": row["suggestion_kind"],
                "reason": row["reason"],
            },
        }
        for row in bb.synthesize(source_db, how="cache", version="sample")
    ]
    assert produced == _cache_fixture_rows(source_db)


@pytest.mark.parametrize("how", ["pattern", "cache"])
def test_all_zero_counts_give_no_rows(how):
    rows = bb.synthesize(
        "mondo", how=how, n_valid=0, n_repairable=0, n_invalid=0, missing=0
    )
    assert rows == []


@pytest.mark.parametrize("how", ["pattern", "cache"])
def test_counts_are_upper_bounds_and_missing_is_exact(how):
    rows = bb.synthesize(
        "go", how=how, n_valid=1, n_repairable=1, n_invalid=1, missing=3
    )
    counts = {c: sum(r["category"] == c for r in rows) for c in _CATEGORIES}
    assert counts["missing"] == 3
    assert counts["valid"] <= 1
    assert counts["repairable"] <= 1
    assert counts["invalid"] <= 1


_CATEGORIES = ("valid", "repairable", "invalid", "missing")


@pytest.mark.parametrize(
    "bad",
    [{"n_valid": -1}, {"missing": 1.5}, {"n_invalid": "2"}, {"n_repairable": True}],
)
def test_counts_have_to_be_non_negative_integers(bad):
    with pytest.raises(ValueError, match="non-negative integer"):
        bb.synthesize("mondo", **bad)


@pytest.mark.parametrize("how", ["remote", "existence", "Pattern"])
def test_only_offline_modes_are_accepted(how, monkeypatch):
    import biobouncer._remote as remote

    def _forbidden(*args, **kwargs):
        raise AssertionError("synthesize never uses the network")

    monkeypatch.setattr(remote, "_http_get", _forbidden)
    with pytest.raises(ValueError, match="how="):
        bb.synthesize("mondo", how=how)
