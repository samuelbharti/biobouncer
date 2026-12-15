"""Offline coverage for the snapshot builder. The network download is not tested."""

import urllib.error

import pytest

import biobouncer
from biobouncer import NoBuilderError
from biobouncer._cache import parse_hgnc_tsv, parse_obo
from biobouncer._registry import get_source


def test_parse_obo_extracts_version_and_only_matching_ids():
    text = "\n".join(
        [
            "format-version: 1.2",
            "data-version: releases/2026-07-06",
            "",
            "[Term]",
            "id: MONDO:0005148",
            "name: type 2 diabetes mellitus",
            "",
            "[Term]",
            "id: MONDO:0007739",
            "",
            "[Typedef]",
            "id: RO:0002211",
        ]
    )
    version, ids, retired = parse_obo(text, get_source("mondo").pattern)
    assert version == "2026-07-06"
    assert ids == ["MONDO:0005148", "MONDO:0007739"]
    assert retired == {}


def test_parse_hgnc_tsv_extracts_approved_and_retired():
    header = "\t".join(["symbol", "status", "prev_symbol", "alias_symbol"])
    rows = [
        "TP53\tApproved\t\tP53",
        "KMT2A\tApproved\tMLL\tMLL1|ALL-1",
        "KMT2D\tApproved\tMLL2|MLL4\t",
        "EGFR\tEntry Withdrawn\t\t",  # withdrawn, excluded from the approved set
        "CARS1\tApproved\tCARS\t",
        "FOO\tApproved\tSHARED\t",  # SHARED maps to two genes, so it is dropped
        "BAR\tApproved\tSHARED\t",
        "BAZ\tApproved\tTP53\t",  # TP53 is approved, so it is never retired
        "GENEA\tApproved\tOLD1\t",  # a previous symbol wins over an alias
        "GENEB\tApproved\t\tOLD1",
    ]
    version, ids, retired, aliases = parse_hgnc_tsv(
        "\n".join([header, *rows]), get_source("hgnc").pattern
    )
    assert version is None
    assert ids == [
        "BAR",
        "BAZ",
        "CARS1",
        "FOO",
        "GENEA",
        "GENEB",
        "KMT2A",
        "KMT2D",
        "TP53",
    ]
    assert retired == {
        "ALL-1": "KMT2A",
        "CARS": "CARS1",
        "MLL": "KMT2A",
        "MLL1": "KMT2A",
        "MLL2": "KMT2D",
        "MLL4": "KMT2D",
        "OLD1": "GENEA",
        "P53": "TP53",
    }
    # Only the keys that came from alias_symbol (and are not a previous symbol)
    # are aliases; OLD1 is a previous symbol of GENEA, so it is replaced.
    assert aliases == ["ALL-1", "MLL1", "P53"]


def test_pull_writes_the_alias_kind_for_hgnc(tmp_path, monkeypatch):
    import biobouncer._cache as cache

    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    text = "\n".join(
        [
            "\t".join(["symbol", "status", "prev_symbol", "alias_symbol"]),
            "KMT2A\tApproved\tMLL\tHRX",
        ]
    )
    monkeypatch.setattr(cache, "_download_text", lambda url, timeout: text)
    biobouncer.pull("hgnc", version="t1", quiet=True)
    retired = (tmp_path / "hgnc" / "t1.retired.tsv").read_bytes().decode()
    assert retired.splitlines() == ["HRX\tKMT2A\talias", "MLL\tKMT2A"]
    res = biobouncer.check_id(["HRX", "MLL"], "hgnc", how="cache", version="t1")
    assert [(r.suggestion, r.suggestion_kind) for r in res] == [
        ("KMT2A", "alias"),
        ("KMT2A", "replaced"),
    ]


def test_pull_errors_without_builder():
    with pytest.raises(NoBuilderError):
        biobouncer.pull("ensembl")


def test_hgnc_builds_a_dated_snapshot_url():
    # hgnc refreshes through the non-OBO hgnc_tsv builder, which fills the archive
    # date into the download url. The network fetch itself is not exercised here.
    from biobouncer._cache import _BUILDERS

    src = get_source("hgnc")
    assert src.cache["builder"] == "hgnc_tsv"
    url = _BUILDERS["hgnc_tsv"].url(src, None)
    assert src.default_version in url
    assert url.endswith(".txt")


# The cross-language OBO parity input (R runs the same text).
_OBO_PARITY = "\n".join(
    [
        "format-version: 1.2",
        "data-version: releases/2026-01-01",
        "",
        "[Term]",
        "id: GO:0006915",
        "name: apoptotic process",
        "",
        "[Term]",
        "id: GO:0006917",
        "name: obsolete induction of apoptosis",
        "is_obsolete: true",
        "replaced_by: GO:0006915",
        "",
        "[Term]",
        "id: GO:0008150",
        "name: biological_process",
        "alt_id: GO:0000004",
        "",
        "[Term]",
        "id: GO:0000005",
        "name: obsolete term with no replacement",
        "is_obsolete: true",
        "consider: GO:0008150",
        "",
        "[Typedef]",
        "id: part_of",
        "name: part of",
    ]
)


def test_parse_obo_drops_obsolete_terms_and_maps_successors():
    version, ids, retired = parse_obo(_OBO_PARITY, get_source("go").pattern)
    assert version == "2026-01-01"
    assert ids == ["GO:0006915", "GO:0008150"]
    # The retired file format allows an empty successor, so an obsolete term
    # with no replaced_by is kept with none.
    assert retired == {
        "GO:0000004": "GO:0008150",
        "GO:0000005": "",
        "GO:0006917": "GO:0006915",
    }


def test_parse_obo_strips_a_trailing_comment():
    # R strips a " !" comment from a tag value the same way.
    text = "\n".join(
        [
            "[Term]",
            "id: GO:0006917",
            "is_obsolete: true",
            "replaced_by: GO:0006915 ! apoptotic process",
            "[Term]",
            "id: GO:0006915 ! apoptotic process",
        ]
    )
    _, ids, retired = parse_obo(text, get_source("go").pattern)
    assert ids == ["GO:0006915"]
    assert retired == {"GO:0006917": "GO:0006915"}


def test_parse_obo_alt_id_of_an_obsolete_term_follows_its_successor():
    text = "\n".join(
        [
            "[Term]",
            "id: GO:0000010",
            "is_obsolete: true",
            "alt_id: GO:0000011",
            "replaced_by: GO:0000020",
            "replaced_by: GO:0000030",
            "[Term]",
            "id: GO:0000012",
            "is_obsolete: true",
            "alt_id: GO:0000013",
            "[Term]",
            "id: GO:0000020",
        ]
    )
    _, ids, retired = parse_obo(text, get_source("go").pattern)
    assert ids == ["GO:0000020"]
    # The first replaced_by wins; the alt_id of a term with no successor is left
    # out.
    assert retired == {
        "GO:0000010": "GO:0000020",
        "GO:0000011": "GO:0000020",
        "GO:0000012": "",
    }


def test_pull_writes_the_obo_retired_map(tmp_path, monkeypatch):
    import biobouncer._cache as cache

    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(cache, "_download_text", lambda url, timeout: _OBO_PARITY)
    dest = biobouncer.pull("go", quiet=True)
    assert dest == tmp_path / "go" / "2026-01-01.txt"
    assert dest.read_bytes().decode("utf-8").splitlines() == [
        "GO:0006915",
        "GO:0008150",
    ]
    retired = (tmp_path / "go" / "2026-01-01.retired.tsv").read_bytes().decode()
    assert retired.splitlines() == [
        "GO:0000004\tGO:0008150",
        "GO:0000005\t",
        "GO:0006917\tGO:0006915",
    ]
    res = biobouncer.check_id(
        ["GO:0006917", "GO:0000005", "GO:0000004", "GO:0008150"],
        "go",
        how="cache",
        version="2026-01-01",
    )
    assert [(r.valid, r.suggestion) for r in res] == [
        (False, "GO:0006915"),
        (False, None),
        (False, "GO:0008150"),
        (True, None),
    ]


@pytest.mark.parametrize("payload", ["<html><body>Service down</body></html>", ""])
def test_pull_refuses_a_download_with_no_identifiers(tmp_path, monkeypatch, payload):
    import biobouncer._cache as cache

    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(cache, "_download_text", lambda url, timeout: payload)
    with pytest.raises(urllib.error.URLError, match="held no identifiers"):
        biobouncer.pull("mondo", version="2026-01-01", quiet=True)
    assert not any(tmp_path.rglob("*"))  # nothing written
    # The CLI reports it as a failed download.
    from biobouncer.cli import main

    assert main(["pull", "-s", "mondo", "-q"]) == 3
