"""Remote verdicts that read the response body: unreadable 200s, cache bodies,
case and secondary-accession checks, withdrawn records, and cache file names."""

import json

import pytest

import biobouncer
import biobouncer._remote as remote
from biobouncer import RemoteError


@pytest.fixture(autouse=True)
def _isolate_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))


def _stub(body, status=200):
    def _http(url, *args, timeout=30):
        return status, body

    return _http


def _serve(monkeypatch, body, status=200):
    monkeypatch.setattr(remote, "_http_get", _stub(body, status))
    monkeypatch.setattr(remote, "_http_post", _stub(body, status))


# One well-formed id per body-reading resolver, with a 200 body that lacks the
# field its verdict reads.
_UNREADABLE = [
    ("mondo", "MONDO:0005148", None),
    ("mondo", "MONDO:0005148", {"page": {}}),
    ("hgnc", "TP53", {"response": {}}),
    ("hgnc", "TP53", {"response": {"numFound": 1, "docs": [{"status": "Approved"}]}}),
    ("uniprot", "P04637", {"organism": {"taxonId": 9606}}),
    ("refseq", "NM_000546.6", {"error": "Invalid uid"}),
    ("clinvar", "VCV000012345", {"esearchresult": {"ERROR": "bad"}}),
    ("mirbase", "MIMAT0000001", ["not", "an", "object"]),
    ("opentargets", "ENSG00000139618", {"data": None, "errors": [{"message": "x"}]}),
    ("opentargets", "ENSG00000139618", {"data": {"target": None}, "errors": [{}]}),
    ("opentargets", "ENSG00000139618", "<html>outage</html>"),
    ("dbsnp", "rs7412", {}),
]


@pytest.mark.parametrize(("source_db", "ident", "body"), _UNREADABLE)
def test_unreadable_200_raises_and_is_not_cached(monkeypatch, source_db, ident, body):
    _serve(monkeypatch, body)
    with pytest.raises(RemoteError, match="200 response"):
        biobouncer.check_id(ident, source_db=source_db, how="remote")
    resolver = remote._get_resolver(biobouncer._registry.get_source(source_db))
    source = biobouncer._registry.get_source(source_db)
    path = remote._remote_cache_path(resolver.name, resolver.subkey(source), ident)
    assert not path.is_file()


@pytest.mark.parametrize(("source_db", "ident", "body"), _UNREADABLE)
def test_unreadable_200_is_indeterminate_on_request(
    monkeypatch, source_db, ident, body
):
    _serve(monkeypatch, body)
    res = biobouncer.check_id(
        ident, source_db=source_db, how="remote", on_error="indeterminate"
    )[0]
    assert res.valid is None
    assert "200 response" in res.error


def test_counts_accept_digit_strings_where_the_api_sends_them(monkeypatch):
    _serve(monkeypatch, {"esearchresult": {"count": "2"}})
    assert biobouncer.is_valid_id("VCV000012345", "clinvar", how="remote") is True
    _serve(monkeypatch, {"hitCount": "0"})
    assert biobouncer.is_valid_id("MIMAT0000001", "mirbase", how="remote") is False
    # OLS sends a number; a string count does not read.
    _serve(monkeypatch, {"page": {"totalElements": "1"}})
    with pytest.raises(RemoteError):
        biobouncer.check_id("MONDO:0005148", "mondo", how="remote")


def test_old_cache_entry_that_does_not_read_is_refetched(monkeypatch):
    # An older version cached a primary rsID with no body. The current verdict
    # cannot read it, so the entry is ignored and the id fetched again.
    path = remote._remote_cache_path("dbsnp", "refsnp", "rs7412")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"status": 200, "body": None, "fetched_at": "2000-01-01T00:00:00Z"}),
        encoding="utf-8",
    )
    calls = []

    def _fresh(url, timeout=30):
        calls.append(url)
        return 200, {"primary_snapshot_data": {"placements_with_allele": []}}

    monkeypatch.setattr(remote, "_http_get", _fresh)
    res = biobouncer.check_id("rs7412", source_db="dbsnp", how="remote")[0]
    assert res.valid is True
    assert len(calls) == 1
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["body"] == {"primary_snapshot_data": {}}
    assert res.version == record["fetched_at"]


@pytest.mark.parametrize(
    ("resolver", "body", "kept"),
    [
        (
            "uniprot",
            {
                "primaryAccession": "P04637",
                "entryType": "UniProtKB reviewed (Swiss-Prot)",
                "organism": {"taxonId": 9606, "scientificName": "Homo sapiens"},
                "sequence": {"length": 393},
            },
            {
                "primaryAccession": "P04637",
                "entryType": "UniProtKB reviewed (Swiss-Prot)",
                "organism": {"taxonId": 9606},
            },
        ),
        (
            "genenames",
            {
                "response": {
                    "numFound": 1,
                    "docs": [{"symbol": "TP53", "status": "Approved", "hgnc_id": "x"}],
                }
            },
            {
                "response": {
                    "numFound": 1,
                    "docs": [{"status": "Approved", "symbol": "TP53"}],
                }
            },
        ),
        (
            "genenames",
            {"response": {"numFound": 0, "docs": []}},
            {"response": {"numFound": 0, "docs": []}},
        ),
        (
            "dbsnp",
            {"primary_snapshot_data": {"placements_with_allele": [1, 2]}},
            {"primary_snapshot_data": {}},
        ),
        (
            "dbsnp",
            {"withdrawn_snapshot_data": {"withdrawn_time": "2016"}},
            {"withdrawn_snapshot_data": {}},
        ),
        (
            "dbsnp",
            {"merged_snapshot_data": {"merged_into": ["7412", "9"]}},
            {"merged_snapshot_data": {"merged_into": ["7412"]}},
        ),
        (
            "clinvar",
            {"esearchresult": {"count": "1", "idlist": ["12345"]}},
            {"esearchresult": {"count": "1"}},
        ),
        ("mirbase", {"hitCount": 1, "entries": [{}]}, {"hitCount": 1}),
        (
            "refseq",
            {"header": {}, "result": {"uids": ["1"], "1": {"title": "x"}}},
            {"result": {"uids": ["1"]}},
        ),
        (
            "opentargets",
            {"data": {"target": {"id": "ENSG00000139618", "x": 1}}},
            {"data": {"target": {"id": "ENSG00000139618"}}},
        ),
    ],
)
def test_cache_body_keeps_what_the_verdict_reads(resolver, body, kept):
    res = remote._RESOLVERS[resolver]
    assert res.cache_body(200, body) == kept
    # The reduced body gives the same verdict as the full one.
    assert res.exists(200, kept) == res.exists(200, body)
    for ident in ("P04637", "TP53", "rs7412", "VCV1", "MI1", "NM_1", "ENSG1", "tp53"):
        source = None
        assert res.retired(source, ident, kept) == res.retired(source, ident, body)


def test_genenames_wrong_case_suggests_the_approved_symbol(monkeypatch):
    body = {
        "response": {"numFound": 1, "docs": [{"symbol": "TP53", "status": "Approved"}]}
    }
    _serve(monkeypatch, body)
    res = biobouncer.check_id("tp53", source_db="hgnc", how="remote")[0]
    assert (res.valid, res.normalized, res.suggestion) == (False, None, "TP53")
    exact = biobouncer.check_id("TP53", source_db="hgnc", how="remote")[0]
    assert (exact.valid, exact.normalized, exact.suggestion) == (True, "TP53", None)


def test_genenames_case_check_survives_the_cache(monkeypatch):
    body = {
        "response": {"numFound": 1, "docs": [{"symbol": "BRCA1", "status": "Approved"}]}
    }
    _serve(monkeypatch, body)
    biobouncer.check_id("brca1", source_db="hgnc", how="remote")

    def _forbidden(url, timeout=30):
        raise AssertionError("the cached entry has to answer")

    monkeypatch.setattr(remote, "_http_get", _forbidden)
    res = biobouncer.check_id("brca1", source_db="hgnc", how="remote")[0]
    assert (res.valid, res.suggestion) == (False, "BRCA1")


def test_uniprot_secondary_accession_suggests_the_primary(monkeypatch):
    body = {
        "primaryAccession": "P04637",
        "entryType": "UniProtKB reviewed (Swiss-Prot)",
        "organism": {"taxonId": 9606},
    }
    _serve(monkeypatch, body)
    res = biobouncer.check_id("Q15086", source_db="uniprot", how="remote")[0]
    assert (res.valid, res.suggestion) == (False, "P04637")
    # Served again from the cache, the primary accession is still known.
    monkeypatch.setattr(remote, "_http_get", _stub(None, status=500))
    cached = biobouncer.check_id("Q15086", source_db="uniprot", how="remote")[0]
    assert (cached.valid, cached.suggestion) == (False, "P04637")


def test_uniprot_body_without_primary_accession_is_read_as_before(monkeypatch):
    _serve(monkeypatch, {"entryType": "UniProtKB reviewed (Swiss-Prot)"})
    res = biobouncer.check_id("Q15086", source_db="uniprot", how="remote")[0]
    assert (res.valid, res.normalized) == (True, "Q15086")


def test_withdrawn_rsid_is_invalid_with_no_suggestion(monkeypatch):
    _serve(monkeypatch, {"withdrawn_snapshot_data": {"withdrawn_time": "2016"}})
    res = biobouncer.check_id("rs2000023", source_db="dbsnp", how="remote")[0]
    assert (res.valid, res.suggestion, res.error) == (False, None, None)
    path = remote._remote_cache_path("dbsnp", "refsnp", "rs2000023")
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["body"] == {"withdrawn_snapshot_data": {}}


@pytest.mark.parametrize(
    ("ident", "name"),
    [
        ("NM_004006.2:c.100+5del", "NM_004006.2_c.100_5del-4f79262069da.json"),
        ("NM_004006.2:c.100_5del", "NM_004006.2_c.100_5del-2f6e901ca3aa.json"),
        ("tp53", "tp53-24b641060fac.json"),
        ("TP53", "TP53-ec0901093fd9.json"),
        ("MONDO:0005148", "MONDO_0005148-aeb19c0614d9.json"),
    ],
)
def test_remote_cache_file_name_vectors(ident, name):
    path = remote._remote_cache_path("r", "s", ident)
    assert path.name == name
    assert path.parent.name == "s"


def test_hgvs_ids_with_one_safe_name_get_separate_lookups(monkeypatch):
    # c.100+5del and c.100_5del map to one safe name; the hash gives each its own
    # cache file, so the second is fetched instead of served the first's verdict.
    calls = []

    def _mutalyzer(url, timeout=30):
        calls.append(url)
        return (200, None) if "%2B" in url else (422, None)

    monkeypatch.setattr(remote, "_http_get", _mutalyzer)
    ids = ["NM_004006.2:c.100+5del", "NM_004006.2:c.100_5del"]
    first = [r.valid for r in biobouncer.check_id(ids, "hgvs", how="remote")]
    assert first == [True, False]
    assert len(calls) == 2
    again = [r.valid for r in biobouncer.check_id(ids, "hgvs", how="remote")]
    assert again == [True, False]
    assert len(calls) == 2  # both answered from their own cache files
