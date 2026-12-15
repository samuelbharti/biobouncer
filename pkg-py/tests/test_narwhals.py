"""The narwhals adapter: one column check across pandas, polars, and pyarrow."""

import pytest

pytest.importorskip("narwhals")
pd = pytest.importorskip("pandas")

from biobouncer.narwhals import valid_id_mask  # noqa: E402


def test_pandas_column():
    s = pd.Series(["MONDO:0005148", "mondo:5148", "nonsense"], name="term")
    mask = valid_id_mask(s, "mondo")
    assert list(mask) == [True, False, False]


def test_polars_column():
    pl = pytest.importorskip("polars")
    s = pl.Series("term", ["MONDO:0005148", "mondo:5148"])
    mask = valid_id_mask(s, "mondo")
    assert mask.to_list() == [True, False]


def test_pyarrow_column():
    pa = pytest.importorskip("pyarrow")
    arr = pa.chunked_array([["MONDO:0005148", "mondo:5148"]])
    mask = valid_id_mask(arr, "mondo")
    assert mask.to_pylist() == [True, False]


def test_null_cell_is_missing_not_invalid():
    # A missing cell is not a failed identifier, so the mask keeps it True; only
    # the malformed value is False. This holds even in pandas, where a null in
    # a string column reads back as a float NaN.
    s = pd.Series(["MONDO:0005148", None, "nonsense"], name="term")
    mask = valid_id_mask(s, "mondo")
    assert list(mask) == [True, True, False]


def test_cache_mode_threads_through(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    s = pd.Series(["MONDO:0005148", "MONDO:9999999"], name="term")
    mask = valid_id_mask(s, "mondo", how="cache", version="sample")
    assert list(mask) == [True, False]


def test_pandas_mask_keeps_the_index():
    df = pd.DataFrame(
        {"term": ["MONDO:0005148", "bad", "MONDO:0018076"]}, index=["S1", "S2", "S3"]
    )
    mask = valid_id_mask(df["term"], "mondo")
    assert list(mask.index) == ["S1", "S2", "S3"]
    assert df[~mask].index.tolist() == ["S2"]
    ordered = df.sort_values("term", ascending=False)
    assert ordered[~valid_id_mask(ordered["term"], "mondo")].index.tolist() == ["S2"]


def test_indeterminate_value_is_false(tmp_path, monkeypatch):
    import biobouncer._remote as remote

    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))

    def _mixed(url, timeout=30):
        if "obo_id=MONDO:0005148" in url:
            return 200, {"page": {"totalElements": 1}}
        raise remote.RemoteError("connection refused")

    monkeypatch.setattr(remote, "_http_get", _mixed)
    s = pd.Series(["MONDO:0005148", "MONDO:0000001", None], name="term")
    mask = valid_id_mask(s, "mondo", how="remote", on_error="indeterminate")
    # The unchecked id is never passed silently; the missing cell still passes.
    assert list(mask) == [True, False, True]
