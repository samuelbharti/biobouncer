"""The Shiny rule: None for a valid input, a message for an invalid one.

shiny_validate calls a rule with the input's value, so these tests call the rule
directly and need neither shiny nor shiny_validate.
"""

import pytest

from biobouncer import RemoteError
from biobouncer.shiny import id_rule


def test_valid_value_returns_none():
    rule = id_rule("mondo")
    assert rule("MONDO:0005148") is None


def test_invalid_value_names_the_suggestion():
    rule = id_rule("mondo")
    assert (
        rule("mondo:5148")
        == "'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148?"
    )


def test_invalid_value_without_a_suggestion():
    rule = id_rule("mondo")
    assert rule("banana") == "'banana' is not a valid mondo id"


@pytest.mark.parametrize("value", [None, "", [], (), ["", None]])
def test_empty_value_is_left_to_required(value):
    # check.required() decides whether a value is needed, so an empty input
    # passes this rule.
    assert id_rule("mondo")(value) is None


@pytest.mark.parametrize("value", ["   ", " \t", "\u00a0"])
def test_whitespace_only_value_fails(value):
    # check.required() counts whitespace as filled in, so this rule fails it.
    assert id_rule("mondo")(value) == f"'{value}' is not a valid mondo id"


def test_whitespace_only_element_fails():
    rule = id_rule("mondo")
    assert rule(("MONDO:0005148", "", "  ")) == "'  ' is not a valid mondo id"


def test_surrounding_whitespace_still_fails():
    rule = id_rule("mondo")
    assert (
        rule(" MONDO:0005148 ")
        == "' MONDO:0005148 ' is not a valid mondo id; did you mean MONDO:0005148?"
    )


def test_multiple_values_are_checked_one_by_one():
    rule = id_rule("mondo")
    assert rule(("MONDO:0005148", "MONDO:0018076")) is None
    assert rule(["MONDO:0005148", "", None]) is None
    assert (
        rule(("MONDO:0005148", "banana", "mondo:5148"))
        == "'banana' is not a valid mondo id"
    )


def test_custom_message_replaces_the_default():
    rule = id_rule("mondo", message="Enter a MONDO id, for example MONDO:0005148")
    assert rule("MONDO:0005148") is None
    assert rule("mondo:5148") == "Enter a MONDO id, for example MONDO:0005148"
    assert rule(None) is None


def test_message_has_to_be_a_string():
    with pytest.raises(TypeError, match="message has to be a string"):
        id_rule("mondo", message=42)


def test_cache_mode_threads_through(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    rule = id_rule("hgnc", how="cache", version="sample")
    assert rule("TP53") is None
    assert rule("MLL") == "'MLL' is not a valid hgnc id; did you mean KMT2A?"
    assert rule("NOTAGENEZZZ") == "'NOTAGENEZZZ' is not a valid hgnc id"


def test_species_threads_through():
    rule = id_rule("ensembl", species="human")
    assert rule("ENSG00000141510") is None
    assert (
        rule("ENSMUSG00000059552") == "'ENSMUSG00000059552' is not a valid ensembl id"
    )


def _refuse_connections(monkeypatch, tmp_path):
    import biobouncer._remote as remote

    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    calls = []

    def _boom(url, timeout=30):
        calls.append(url)
        raise remote.RemoteError("connection refused")

    monkeypatch.setattr(remote, "_http_get", _boom)
    return calls


def test_on_error_and_refresh_pass_through(tmp_path, monkeypatch):
    calls = _refuse_connections(monkeypatch, tmp_path)
    rule = id_rule("mondo", how="remote", on_error="indeterminate", refresh=True)
    assert rule("MONDO:0005148").startswith(
        "'MONDO:0005148' could not be checked against mondo: "
    )
    assert calls


def test_remote_failure_raises_by_default(tmp_path, monkeypatch):
    _refuse_connections(monkeypatch, tmp_path)
    rule = id_rule("mondo", how="remote")
    with pytest.raises(RemoteError):
        rule("MONDO:0005148")
