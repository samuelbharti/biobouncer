"""The validate-and-repair report: the 'clean my column' entry point."""

import pytest

import biobouncer as bg

# A fixed hgnc column exercised across backends: one valid, one repairable
# (retired to a successor), one unmappable, one missing.
_COLUMN = ["TP53", "MLL", "ZZZZZZZZZZ", None]
_REPAIRED = ["TP53", "KMT2A", "ZZZZZZZZZZ", None]


def test_report_from_a_list_needs_no_frame_dependency():
    rep = bg.report(_COLUMN, "hgnc", how="cache")
    assert len(rep) == 4
    assert rep.source_db == "hgnc"
    assert rep.how == "cache"
    assert [r.input for r in rep.results] == _COLUMN
    assert rep.summary == {
        "total": 4,
        "valid": 1,
        "invalid": 2,
        "repairable": 1,
        "missing": 1,
        "indeterminate": 0,
    }
    assert "1 repairable" in repr(rep)


def test_repair_substitutes_only_fixable_values():
    rep = bg.report(_COLUMN, "hgnc", how="cache")
    # valid kept, retired -> successor, unmappable kept, missing kept.
    assert rep.repair() == _REPAIRED


def test_to_frame_defaults_to_pandas_for_a_list():
    pytest.importorskip("narwhals")
    pd = pytest.importorskip("pandas")
    frame = bg.report(_COLUMN, "hgnc", how="cache").to_frame()
    assert isinstance(frame, pd.DataFrame)
    assert list(frame.columns) == [
        "input",
        "valid",
        "normalized",
        "suggestion",
        "suggestion_kind",
        "reason",
        "error",
    ]
    assert frame["suggestion"].iloc[1] == "KMT2A"
    assert frame["reason"].iloc[1] == "not_current"
    assert bool(frame["valid"].iloc[0]) is True


def test_pandas_series_round_trips_to_pandas():
    pytest.importorskip("narwhals")
    pd = pytest.importorskip("pandas")
    s = pd.Series(_COLUMN, name="gene")
    rep = bg.report(s, "hgnc", how="cache")
    repaired = rep.repair()
    assert isinstance(repaired, pd.Series)
    assert repaired.name == "gene"
    assert repaired.iloc[1] == "KMT2A"
    assert pd.isna(repaired.iloc[3])
    assert isinstance(rep.to_frame(), pd.DataFrame)


def test_polars_series_round_trips_to_polars():
    pytest.importorskip("narwhals")
    pl = pytest.importorskip("polars")
    s = pl.Series("gene", _COLUMN)
    rep = bg.report(s, "hgnc", how="cache")
    repaired = rep.repair()
    assert isinstance(repaired, pl.Series)
    assert repaired.to_list() == _REPAIRED


def test_report_threads_pattern_mode_and_species():
    # pattern mode over a plain list needs no snapshot and no network.
    rep = bg.report(["MONDO:0005148", "mondo:5148"], "mondo")
    assert [r.valid for r in rep.results] == [True, False]
    assert rep.repair() == ["MONDO:0005148", "MONDO:0005148"]


def test_repair_keeps_a_pandas_index():
    pd = pytest.importorskip("pandas")
    pytest.importorskip("narwhals")
    df = pd.DataFrame({"gene": ["MLL", "TP53", "ZZZZZZZZZZ"]}, index=["S1", "S2", "S3"])
    df["gene"] = bg.report(df["gene"], "hgnc", how="cache").repair()
    assert df["gene"].tolist() == ["KMT2A", "TP53", "ZZZZZZZZZZ"]
    shuffled = pd.Series(["TP53", "MLL"], index=[7, 3], name="gene")
    repaired = bg.report(shuffled, "hgnc", how="cache").repair()
    assert list(repaired.index) == [7, 3]
    assert repaired.name == "gene"


def test_repair_skips_edit_distance_guesses_unless_fuzzy():
    # The guesses from the review: none of these is the gene the user meant for
    # certain, so repair() leaves them alone by default. P53 is different: HGNC
    # lists p53 as an alias of TP53, so it is an alias and repair() applies it.
    column = ["CD3", "CAP", "BRCA3", "B4", "X1", "P53", "MLL", "tp53"]
    rep = bg.report(column, "hgnc", how="cache", version="2026-07-07")
    kinds = [r.suggestion_kind for r in rep.results]
    assert kinds[:5] == ["nearest"] * 5
    assert kinds[5:] == ["alias", "replaced", "format"]
    assert rep.repair() == [*column[:5], "TP53", "KMT2A", "TP53"]
    guessed = [r.suggestion for r in rep.results[:5]]
    assert rep.repair(fuzzy=True) == [*guessed, "TP53", "KMT2A", "TP53"]
    # repairable counts what repair() applies by default.
    assert rep.summary["repairable"] == 3
    assert rep.summary["invalid"] == 8


def test_repair_applies_alias_and_format_kinds():
    rep = bg.report(["ERBB1", " TP53 ", "mondo"], "hgnc", how="cache", version="sample")
    assert [r.suggestion_kind for r in rep.results[:2]] == ["alias", "format"]
    assert rep.repair()[:2] == ["EGFR", "TP53"]


def test_frame_carries_the_kind():
    pytest.importorskip("narwhals")
    pytest.importorskip("pandas")
    frame = bg.report(["MLL", "TP52"], "hgnc", how="cache", version="sample").to_frame()
    assert list(frame["suggestion_kind"]) == ["replaced", "nearest"]
