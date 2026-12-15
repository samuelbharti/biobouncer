"""The pandera adapter: a Check for validating columns of identifiers."""

import pytest

pytest.importorskip("pandera")

import pandas as pd  # noqa: E402
import pandera.pandas as pa  # noqa: E402

from biobouncer.checks import is_id  # noqa: E402


def _schema(**kwargs):
    return pa.DataFrameSchema({"term": pa.Column(str, is_id("mondo", **kwargs))})


def test_valid_column_passes():
    df = pd.DataFrame({"term": ["MONDO:0005148", "MONDO:0018076"]})
    validated = _schema().validate(df)
    assert list(validated["term"]) == ["MONDO:0005148", "MONDO:0018076"]


def test_invalid_column_raises():
    df = pd.DataFrame({"term": ["MONDO:0005148", "mondo:5148"]})
    with pytest.raises(pa.errors.SchemaError):
        _schema().validate(df)


def test_failure_case_reports_the_bad_value():
    df = pd.DataFrame({"term": ["MONDO:0005148", "mondo:5148"]})
    try:
        _schema().validate(df, lazy=False)
    except pa.errors.SchemaError as err:
        assert "mondo:5148" in str(err.failure_cases["failure_case"].tolist())
    else:  # pragma: no cover - the schema has to fail
        pytest.fail("expected a SchemaError")


def test_null_cell_passes_when_column_is_nullable():
    # A missing cell is governed by column nullability, not flagged by the id
    # check, so a nullable column with a null value validates.
    schema = pa.DataFrameSchema({"term": pa.Column(str, is_id("mondo"), nullable=True)})
    df = pd.DataFrame({"term": ["MONDO:0005148", None]})
    validated = schema.validate(df)  # does not raise on the null cell
    assert validated["term"].iloc[0] == "MONDO:0005148"
    assert pd.isna(validated["term"].iloc[1])


def test_cache_mode_threads_through(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    schema = _schema(how="cache", version="sample")
    good = pd.DataFrame({"term": ["MONDO:0005148"]})
    assert list(schema.validate(good)["term"]) == ["MONDO:0005148"]
    bad = pd.DataFrame({"term": ["MONDO:9999999"]})
    with pytest.raises(pa.errors.SchemaError):
        schema.validate(bad)


def test_error_names_each_failing_value_and_its_suggestion(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    schema = pa.DataFrameSchema(
        {"gene": pa.Column(str, is_id("hgnc", how="cache", version="sample"))}
    )
    df = pd.DataFrame({"gene": ["TP53", "MLL", "NOTAGENEZZZ", "MLL"]})
    with pytest.raises(pa.errors.SchemaError) as excinfo:
        schema.validate(df)
    message = str(excinfo.value)
    assert "'MLL' is not a valid hgnc id; did you mean KMT2A?" in message
    assert "'NOTAGENEZZZ' is not a valid hgnc id" in message
    # A repeated failing value is named once.
    assert message.count("'MLL' is not") == 1


def test_a_fixed_error_message_is_kept():
    schema = pa.DataFrameSchema(
        {"term": pa.Column(str, is_id("mondo", error="bad mondo term"))}
    )
    with pytest.raises(pa.errors.SchemaError, match="bad mondo term"):
        schema.validate(pd.DataFrame({"term": ["mondo:5148"]}))


def test_indeterminate_value_fails_the_check(tmp_path, monkeypatch):
    import biobouncer._remote as remote

    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))

    def _boom(url, timeout=30):
        raise remote.RemoteError("connection refused")

    monkeypatch.setattr(remote, "_http_get", _boom)
    schema = _schema(how="remote", on_error="indeterminate", refresh=True)
    with pytest.raises(pa.errors.SchemaError) as excinfo:
        schema.validate(pd.DataFrame({"term": ["MONDO:0005148"]}))
    assert "could not be checked against mondo" in str(excinfo.value)


def test_error_keeps_a_value_that_holds_a_greater_than_sign():
    schema = pa.DataFrameSchema({"v": pa.Column(str, is_id("hgvs"))})
    with pytest.raises(pa.errors.SchemaError) as excinfo:
        schema.validate(pd.DataFrame({"v": ["NM_000546.6:c.743G>"]}))
    assert "'NM_000546.6:c.743G>' is not a valid hgvs id." in str(excinfo.value)


def test_lazy_errors_name_the_suggestion(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    schema = pa.DataFrameSchema(
        {"gene": pa.Column(str, is_id("hgnc", how="cache", version="sample"))}
    )
    with pytest.raises(pa.errors.SchemaErrors) as excinfo:
        schema.validate(pd.DataFrame({"gene": ["MLL"]}), lazy=True)
    checks = set(excinfo.value.failure_cases["check"])
    assert checks == {"'MLL' is not a valid hgnc id; did you mean KMT2A?"}
