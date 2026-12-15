"""The reason code of an invalid result, and the order in which codes win."""

import pytest

import biobouncer
import biobouncer._remote as remote
from biobouncer._pattern import REASONS


@pytest.fixture(autouse=True)
def _isolate_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))


def _serve(monkeypatch, status, body):
    def _http(url, *args, timeout=30):
        return status, body

    monkeypatch.setattr(remote, "_http_get", _http)


def _unreachable(url, *args, timeout=30):
    raise remote.RemoteError("the service is down")


def test_codes_are_listed_in_precedence_order():
    assert REASONS == (
        "wrong_prefix",
        "malformed",
        "species_mismatch",
        "not_current",
        "not_found",
    )


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("GO:0006915", "wrong_prefix"),
        ("NCBITaxon:9606", "wrong_prefix"),
        ("hgnc.symbol:TP53", "wrong_prefix"),
        ("http://purl.obolibrary.org/obo/GO_0006915", "wrong_prefix"),
        ("http://identifiers.org/GO_0006915", "wrong_prefix"),
        ("http://example.org/obo/GO_0006915", "malformed"),
        ("GO:", "malformed"),
        ("1GO:0006915", "malformed"),
        ("GO :0006915", "malformed"),
        ("GO_0006915", "malformed"),
        ("MONDO:abc", "malformed"),
        ("mondo:abc", "malformed"),
        ("", "malformed"),
    ],
)
def test_pattern_reason_against_mondo(value, reason):
    result = biobouncer.check_id(value, "mondo")[0]
    assert result.valid is False
    assert result.reason == reason


def test_an_alt_prefix_is_not_a_wrong_prefix():
    result = biobouncer.check_id("Orphanet:abc", "orphanet")[0]
    assert (result.valid, result.reason) == (False, "malformed")


def test_valid_and_missing_values_have_no_reason():
    results = biobouncer.check_id(["MONDO:0005148", None], "mondo")
    assert [r.reason for r in results] == [None, None]


def test_species_mismatch_in_pattern_mode():
    result = biobouncer.check_id("ENSMUSG00000059552", "ensembl", species="human")[0]
    assert result.reason == "species_mismatch"


def test_malformed_comes_before_species_mismatch():
    result = biobouncer.check_id("ensmusg00000059552", "ensembl", species="human")[0]
    assert (result.suggestion, result.reason) == (None, "malformed")


def test_existence_mode_gives_the_reason_of_the_mode_that_answered():
    result = biobouncer.check_id(
        "MONDO:9999999", "mondo", how="existence", version="sample"
    )[0]
    assert (result.how, result.reason) == ("cache", "not_found")


def test_an_inactive_uniprot_entry_is_not_current(monkeypatch):
    _serve(monkeypatch, 200, {"entryType": "Inactive"})
    result = biobouncer.check_id("O99999", "uniprot", how="remote")[0]
    assert (result.valid, result.reason) == (False, "not_current")


def test_an_unknown_uniprot_accession_is_not_found(monkeypatch):
    _serve(monkeypatch, 404, None)
    result = biobouncer.check_id("O99998", "uniprot", how="remote")[0]
    assert (result.valid, result.reason) == (False, "not_found")


def test_the_reason_is_the_same_from_the_remote_cache(monkeypatch):
    _serve(monkeypatch, 200, {"entryType": "Inactive"})
    first = biobouncer.check_id("O99999", "uniprot", how="remote")[0]
    monkeypatch.setattr(remote, "_http_get", _unreachable)
    second = biobouncer.check_id("O99999", "uniprot", how="remote")[0]
    assert first.reason == second.reason == "not_current"


def test_species_mismatch_comes_before_not_current_remotely(monkeypatch):
    # A secondary accession of a human entry, checked as mouse.
    body = {
        "primaryAccession": "P04637",
        "entryType": "UniProtKB reviewed (Swiss-Prot)",
        "organism": {"taxonId": 9606},
    }
    _serve(monkeypatch, 200, body)
    result = biobouncer.check_id("Q15086", "uniprot", how="remote", species="mouse")[0]
    assert (result.suggestion, result.reason) == (None, "species_mismatch")


def test_a_malformed_input_stays_malformed_when_its_repair_cannot_be_checked(
    monkeypatch,
):
    monkeypatch.setattr(remote, "_http_get", _unreachable)
    result = biobouncer.check_id(
        "mondo:5148", "mondo", how="remote", on_error="indeterminate"
    )[0]
    assert (result.valid, result.error, result.reason) == (False, None, "malformed")


def test_an_indeterminate_value_has_no_reason(monkeypatch):
    monkeypatch.setattr(remote, "_http_get", _unreachable)
    result = biobouncer.check_id(
        "MONDO:0005148", "mondo", how="remote", on_error="indeterminate"
    )[0]
    assert result.valid is None
    assert result.error is not None
    assert result.reason is None
