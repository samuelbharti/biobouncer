"""Behavior of the public check_id and is_valid_id functions."""

import pytest

import biobouncer


def test_sources_are_sorted_and_include_mondo():
    keys = biobouncer.sources()
    assert "mondo" in keys
    assert keys == sorted(keys)


def test_scalar_returns_one_result():
    results = biobouncer.check_id("MONDO:0005148", source_db="mondo")
    assert len(results) == 1
    assert results[0].valid is True
    assert results[0].normalized == "MONDO:0005148"
    assert results[0].how == "pattern"
    assert results[0].version is None


def test_vector_preserves_order_and_length():
    xs = ["MONDO:0005148", "nonsense", "mondo:5148"]
    results = biobouncer.check_id(xs, source_db="mondo")
    assert [r.input for r in results] == xs
    assert [r.valid for r in results] == [True, False, False]
    assert results[2].suggestion == "MONDO:0005148"


def test_species_is_echoed():
    result = biobouncer.check_id(
        "ENSG00000139618", source_db="ensembl", species="homo_sapiens"
    )[0]
    assert result.species == "homo_sapiens"


def test_is_valid_id_scalar_and_vector():
    assert biobouncer.is_valid_id("MONDO:0005148", source_db="mondo") is True
    assert biobouncer.is_valid_id(["MONDO:0005148", "x"], source_db="mondo") == [
        True,
        False,
    ]


def test_source_info_has_example_and_modes():
    info = {row["key"]: row for row in biobouncer.source_info()}
    assert set(info["mondo"]) == {
        "key",
        "name",
        "example",
        "modes",
        "species_aware",
        "version_aware",
    }
    assert info["mondo"]["example"] == "MONDO:0005148"
    assert info["mondo"]["modes"] == ["pattern", "cache", "remote"]
    assert info["drugbank"]["modes"] == ["pattern"]
    # hgnc supports pattern, cache (a bundled snapshot), and remote (genenames).
    assert info["hgnc"]["modes"] == ["pattern", "cache", "remote"]


def test_every_source_example_is_valid_in_pattern_mode():
    for row in biobouncer.source_info():
        assert row["example"] is not None
        assert biobouncer.is_valid_id(row["example"], source_db=row["key"]), row["key"]


def test_unknown_source_raises():
    with pytest.raises(biobouncer.UnknownSourceError, match="Unknown source_db"):
        biobouncer.check_id("x", source_db="not_a_source")


def test_invalid_mode_raises():
    with pytest.raises(biobouncer.InvalidModeError, match="Invalid mode"):
        biobouncer.check_id("MONDO:0005148", source_db="mondo", how="bogus")


def test_missing_values_propagate_as_none():
    results = biobouncer.check_id(
        [None, "MONDO:0005148", float("nan")], source_db="mondo"
    )
    assert results[0].input is None
    assert results[0].valid is None
    assert results[0].normalized is None
    assert results[0].suggestion is None
    assert results[1].valid is True
    assert results[2].valid is None


def test_is_valid_id_returns_none_for_missing():
    assert biobouncer.is_valid_id(None, source_db="mondo") is None
    assert biobouncer.is_valid_id(["MONDO:0005148", None], source_db="mondo") == [
        True,
        None,
    ]


def test_empty_input_returns_empty_list():
    assert biobouncer.check_id([], source_db="mondo") == []


def test_rejects_unsupported_input_types():
    with pytest.raises(TypeError):
        biobouncer.check_id({"MONDO:0005148": 1}, source_db="mondo")
    with pytest.raises(TypeError):
        biobouncer.check_id(b"MONDO:0005148", source_db="mondo")


def test_rejects_non_string_source_db():
    with pytest.raises(TypeError):
        biobouncer.check_id("x", source_db=1)
    with pytest.raises(TypeError):
        biobouncer.check_id("x", source_db=["mondo", "efo"])


def test_pyarrow_nulls_are_missing():
    pa = pytest.importorskip("pyarrow")
    arr = pa.array(["MONDO:0005148", None, "mondo:5148"])
    res = biobouncer.check_id(arr, "mondo")
    assert [(r.input, r.valid) for r in res] == [
        ("MONDO:0005148", True),
        (None, None),
        ("mondo:5148", False),
    ]
    assert biobouncer.is_valid_id(pa.chunked_array([arr]), "mondo") == [
        True,
        None,
        False,
    ]
    assert biobouncer.is_valid_id(pa.NA, "hgnc") is None
    assert biobouncer.is_valid_id([pa.scalar(None, pa.string())], "hgnc") == [None]
    assert biobouncer.is_valid_id(pa.scalar("TP53"), "hgnc") is True


def test_numpy_float_nan_of_any_width_is_missing():
    np = pytest.importorskip("numpy")
    values = [np.float32("nan"), np.float16("nan"), np.float64("nan"), float("nan")]
    assert biobouncer.is_valid_id(values, "hgnc") == [None, None, None, None]
    assert biobouncer.is_valid_id(np.array([np.nan], dtype=np.float32), "hgnc") == [
        None
    ]


def test_integral_float_is_checked_without_a_decimal():
    np = pytest.importorskip("numpy")
    pd = pytest.importorskip("pandas")
    res = biobouncer.check_id([97490.0, np.float32(97490.0), 0.5, 97490], "mgi")
    assert [r.input for r in res] == ["97490", "97490", "0.5", "97490"]
    assert res[0].suggestion == "MGI:97490"
    # A pandas integer column with a missing cell is float64 underneath.
    col = pd.Series([97490, None])
    assert [r.input for r in biobouncer.check_id(col, "mgi")] == ["97490", None]


def test_tables_and_bytes_elements_are_refused():
    np = pytest.importorskip("numpy")
    pd = pytest.importorskip("pandas")
    with pytest.raises(TypeError, match="one column"):
        biobouncer.check_id(pd.DataFrame({"MONDO:0005148": ["x"]}), "mondo")
    with pytest.raises(TypeError, match="one column"):
        biobouncer.check_id(np.array([["MONDO:0005148", "x"]]), "mondo")
    with pytest.raises(TypeError, match="Element 1 is bytes"):
        biobouncer.check_id(["MONDO:0005148", b"MONDO:0005148"], "mondo")
    with pytest.raises(TypeError, match="Element 0 is a list"):
        biobouncer.is_valid_id([["MONDO:0005148"]], "mondo")
    with pytest.raises(TypeError, match="one column"):
        biobouncer.report(pd.DataFrame({"gene": ["TP53"]}), "hgnc")


def test_boolean_elements_are_refused():
    # R and JS refuse TRUE/FALSE too, so no language checks "True" or "1".
    with pytest.raises(TypeError, match="Element 1 is a boolean"):
        biobouncer.check_id(["MONDO:0005148", True], "mondo")


def test_invalid_version_error_is_exported():
    assert "InvalidVersionError" in biobouncer.__all__
    with pytest.raises(biobouncer.InvalidVersionError):
        biobouncer.check_id("MONDO:0005148", "mondo", how="cache", version="../x")
