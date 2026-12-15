"""Existence mode: a snapshot when one is installed, else remote, else pattern.

Each test installs a network stub that errors when it should not be reached, so
the chosen path (snapshot vs live) is unambiguous. Every result's ``how`` names
the mode that answered, never "existence".
"""

import pytest

import biobouncer
import biobouncer._remote as remote


def _forbidden(url, timeout=30):
    raise AssertionError("existence went to the network, not the snapshot")


def _stub_mondo_present(url, timeout=30):
    if "obo_id=MONDO:0005148" in url:
        return 200, {"page": {"totalElements": 1}}
    return 404, None


@pytest.fixture(autouse=True)
def _isolate_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))


def _install(tmp_path, source_db, version, ids):
    folder = tmp_path / source_db
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{version}.txt").write_text("\n".join(ids) + "\n", encoding="utf-8")


def test_existence_uses_the_named_snapshot(monkeypatch):
    monkeypatch.setattr(remote, "_http_get", _forbidden)
    res = biobouncer.check_id(
        ["MONDO:0005148", "MONDO:9999999", "mondo:5148"],
        source_db="mondo",
        how="existence",
        version="sample",
    )
    assert [r.valid for r in res] == [True, False, False]
    assert [r.normalized for r in res] == ["MONDO:0005148", None, None]
    assert [r.suggestion for r in res] == [None, None, "MONDO:0005148"]
    assert all(r.how == "cache" for r in res)
    assert all(r.version == "sample" for r in res)


def test_existence_uses_the_pinned_snapshot_without_a_version(monkeypatch):
    # hgnc pins default_version 2026-07-07, which ships with the package.
    monkeypatch.setattr(remote, "_http_get", _forbidden)
    res = biobouncer.check_id("TP53", source_db="hgnc", how="existence")[0]
    assert (res.valid, res.how, res.version) == (True, "cache", "2026-07-07")


def test_existence_uses_the_newest_pulled_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(remote, "_http_get", _forbidden)
    _install(tmp_path, "mondo", "2026-01-01", ["MONDO:0005148"])
    _install(tmp_path, "mondo", "2026-02-01", ["MONDO:0005148"])
    res = biobouncer.check_id("MONDO:0005148", source_db="mondo", how="existence")[0]
    assert (res.valid, res.how, res.version) == (True, "cache", "2026-02-01")


def test_existence_never_uses_the_sample_without_asking(monkeypatch):
    # Only the bundled sample is installed for mondo, so existence goes remote.
    monkeypatch.setattr(remote, "_http_get", _stub_mondo_present)
    res = biobouncer.check_id(
        ["MONDO:0005148", "MONDO:9999999"], source_db="mondo", how="existence"
    )
    assert [r.valid for r in res] == [True, False]
    assert all(r.how == "remote" for r in res)
    assert all(r.version and r.version != "sample" for r in res)


def test_existence_with_a_missing_named_version_raises(monkeypatch):
    # A named version that is not installed raises like cache mode; it never
    # silently checks remotely.
    monkeypatch.setattr(remote, "_http_get", _forbidden)
    with pytest.raises(biobouncer.MissingSnapshotError, match="2099-01-01"):
        biobouncer.check_id(
            "MONDO:0005148", source_db="mondo", how="existence", version="2099-01-01"
        )


def test_existence_uses_remote_for_source_without_snapshot(monkeypatch):
    def _uniprot(url, timeout=30):
        if "/uniprotkb/P01308.json" in url:
            return 200, {"entryType": "UniProtKB reviewed (Swiss-Prot)"}
        return 404, None

    monkeypatch.setattr(remote, "_http_get", _uniprot)
    res = biobouncer.check_id("P01308", source_db="uniprot", how="existence")[0]
    assert res.valid is True
    assert res.how == "remote"


def test_existence_degrades_to_pattern_for_pattern_only_source(monkeypatch):
    # cosmic is pattern-only: no snapshot and no resolver. Existence degrades to
    # a shape check instead of raising NoResolverError. No network is touched.
    monkeypatch.setattr(remote, "_http_get", _forbidden)
    res = biobouncer.check_id(
        ["COSM476", "nonsense"], source_db="cosmic", how="existence"
    )
    assert [r.valid for r in res] == [True, False]
    assert all(r.how == "pattern" for r in res)
    assert res[0].version is None


def test_report_records_the_mode_existence_used(monkeypatch):
    monkeypatch.setattr(remote, "_http_get", _forbidden)
    rep = biobouncer.report(
        ["MONDO:0005148"], "mondo", how="existence", version="sample"
    )
    assert rep.how == "cache"
    assert "(cache mode)" in repr(rep)
