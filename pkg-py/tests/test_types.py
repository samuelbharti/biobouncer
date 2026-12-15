"""The pydantic adapter: a validating identifier type."""

import pytest

pytest.importorskip("pydantic")

from pydantic import BaseModel, ValidationError  # noqa: E402

from biobouncer.types import Id  # noqa: E402


def test_valid_identifier_passes():
    MondoId = Id("mondo")

    class Row(BaseModel):
        term: MondoId

    assert Row(term="MONDO:0005148").term == "MONDO:0005148"


def test_invalid_identifier_raises():
    MondoId = Id("mondo")

    class Row(BaseModel):
        term: MondoId

    with pytest.raises(ValidationError):
        Row(term="mondo:5148")


def test_cache_mode_threads_through(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    SampleMondo = Id("mondo", how="cache", version="sample")

    class Row(BaseModel):
        term: SampleMondo

    assert Row(term="MONDO:0005148").term == "MONDO:0005148"
    with pytest.raises(ValidationError):
        Row(term="MONDO:9999999")


def test_error_message_names_the_suggestion(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    HgncId = Id("hgnc", how="cache", version="sample")

    class Row(BaseModel):
        gene: HgncId

    with pytest.raises(ValidationError) as excinfo:
        Row(gene="MLL")
    message = excinfo.value.errors()[0]["msg"]
    assert message == "Value error, 'MLL' is not a valid hgnc id; did you mean KMT2A?"
    with pytest.raises(ValidationError) as excinfo:
        Row(gene="NOTAGENEZZZ")
    message = excinfo.value.errors()[0]["msg"]
    assert message == "Value error, 'NOTAGENEZZZ' is not a valid hgnc id"


def test_on_error_and_refresh_pass_through(tmp_path, monkeypatch):
    import biobouncer._remote as remote

    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    calls = []

    def _boom(url, timeout=30):
        calls.append(url)
        raise remote.RemoteError("connection refused")

    monkeypatch.setattr(remote, "_http_get", _boom)
    LiveMondo = Id("mondo", how="remote", on_error="indeterminate", refresh=True)

    class Row(BaseModel):
        term: LiveMondo

    with pytest.raises(ValidationError) as excinfo:
        Row(term="MONDO:0005148")
    message = excinfo.value.errors()[0]["msg"]
    assert message.startswith(
        "Value error, 'MONDO:0005148' could not be checked against mondo: "
    )
    assert calls
