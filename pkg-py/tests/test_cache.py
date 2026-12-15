"""Cache mode behavior against the bundled sample snapshot."""

import pytest

import biobouncer
from biobouncer import MissingSnapshotError


@pytest.fixture(autouse=True)
def _isolate_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))


def test_cache_checks_existence():
    res = biobouncer.check_id(
        ["MONDO:0005148", "MONDO:9999999", "mondo:5148"],
        source_db="mondo",
        how="cache",
        version="sample",
    )
    assert [r.valid for r in res] == [True, False, False]
    assert res[0].normalized == "MONDO:0005148"
    assert res[2].suggestion == "MONDO:0005148"
    assert all(r.how == "cache" for r in res)
    assert all(r.version == "sample" for r in res)


def test_absent_suggestion_is_not_offered():
    res = biobouncer.check_id(
        "mondo:9999999", source_db="mondo", how="cache", version="sample"
    )[0]
    assert res.valid is False
    assert res.suggestion is None


def test_cache_never_defaults_to_the_sample():
    # With only the bundled sample installed, cache mode with no version raises,
    # so a check never answers from the small sample without asking for it.
    with pytest.raises(MissingSnapshotError) as excinfo:
        biobouncer.check_id("MONDO:0005148", source_db="mondo", how="cache")
    assert str(excinfo.value) == (
        "No snapshot of 'mondo' is installed. Run pull('mondo') to download "
        "one, or pass version='sample' to use the small bundled sample."
    )
    res = biobouncer.check_id(
        "MONDO:0005148", source_db="mondo", how="cache", version="sample"
    )[0]
    assert res.valid is True
    assert res.version == "sample"


def test_cache_defaults_to_the_newest_pulled_snapshot(tmp_path):
    _install(tmp_path, "mondo", "2026-01-01", ["MONDO:0005148"])
    res = biobouncer.check_id("MONDO:0005148", source_db="mondo", how="cache")[0]
    assert res.valid is True
    assert res.version == "2026-01-01"


def test_cache_default_prefers_pinned_default_version():
    # hgnc pins default_version; the default resolves to it, not the sample.
    res = biobouncer.check_id("TP53", source_db="hgnc", how="cache")[0]
    assert res.valid is True
    assert res.version == "2026-07-07"


def test_cache_without_any_snapshot_names_pull_only(monkeypatch, tmp_path):
    # A builder source with nothing installed, not even the sample, names pull()
    # and does not offer the sample.
    import biobouncer._cache as cache

    monkeypatch.setattr(cache, "_bundled_root", lambda: tmp_path / "none")
    with pytest.raises(MissingSnapshotError) as excinfo:
        biobouncer.check_id("DOID:9352", source_db="doid", how="cache")
    assert str(excinfo.value) == (
        "No snapshot of 'doid' is installed. Run pull('doid') to download one."
    )


def test_missing_snapshot_errors():
    with pytest.raises(MissingSnapshotError):
        biobouncer.check_id(
            "MONDO:0005148", source_db="mondo", how="cache", version="2099-01"
        )


@pytest.mark.parametrize(
    "version", ["../../etc/passwd", "..\\..\\secret", "a/b", "sub/../x", ""]
)
def test_cache_rejects_traversal_version(version):
    # A version that could escape the snapshot directory is refused, not read.
    from biobouncer._cache import InvalidVersionError

    with pytest.raises(InvalidVersionError):
        biobouncer.check_id(
            "MONDO:0005148", source_db="mondo", how="cache", version=version
        )


def test_pull_rejects_traversal_version():
    from biobouncer._cache import InvalidVersionError

    with pytest.raises(InvalidVersionError):
        biobouncer.pull("mondo", version="../../evil")


def test_cache_dir_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    assert biobouncer.cache_dir() == tmp_path


def test_snapshots_lists_bundled_sample():
    snaps = biobouncer.snapshots()
    mondo = [s for s in snaps if s["source"] == "mondo" and s["version"] == "sample"]
    assert len(mondo) == 1
    assert mondo[0]["location"] == "bundled"
    assert mondo[0]["n_ids"] > 0


def test_snapshots_include_the_new_obo_samples():
    snaps = biobouncer.snapshots()
    bundled = {
        s["source"]
        for s in snaps
        if s["version"] == "sample" and s["location"] == "bundled"
    }
    assert {"bto", "cl", "doid", "hp", "mp", "pato", "so", "uberon"} <= bundled


def _install(tmp_path, source_db, version, ids, retired=None):
    folder = tmp_path / source_db
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{version}.txt").write_text("\n".join(ids) + "\n", encoding="utf-8")
    if retired is not None:
        lines = [f"{old}\t{new}" for old, new in retired.items()]
        (folder / f"{version}.retired.tsv").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )


def test_retired_id_with_no_successor_gets_no_suggestion(tmp_path):
    # Rule 1 applies even with an empty successor: no edit-distance guess.
    _install(tmp_path, "hgnc", "t1", ["TP53", "TP63"], {"TP52": ""})
    res = biobouncer.check_id("TP52", "hgnc", how="cache", version="t1")[0]
    assert (res.valid, res.suggestion) == (False, None)
    # A retired id is not current even when it has no successor.
    assert res.reason == "not_current"
    # Without the retired entry the fuzzy match would suggest TP53.
    guess = biobouncer.check_id("TP51", "hgnc", how="cache", version="t1")[0]
    assert guess.suggestion == "TP53"


def test_pattern_repair_chains_into_the_retired_map(tmp_path):
    _install(tmp_path, "go", "t1", ["GO:0006915"], {"GO:0006917": "GO:0006915"})
    for raw in ("go:0006917", "GO:6917", "go:6917"):
        res = biobouncer.check_id(raw, "go", how="cache", version="t1")[0]
        assert (raw, res.valid, res.suggestion) == (raw, False, "GO:0006915")


def test_case_insensitive_retired_match_needs_one_successor(tmp_path):
    _install(
        tmp_path,
        "hgnc",
        "t1",
        ["KMT2A", "KMT2D", "ZZZ1"],
        {"MLL": "KMT2A", "Abc1": "KMT2A", "ABC1": "KMT2D"},
    )
    res = biobouncer.check_id(["mll", "abc1"], "hgnc", how="cache", version="t1")
    assert res[0].suggestion == "KMT2A"
    # abc1 matches two retired keys with different successors, so that rule
    # gives nothing and the edit-distance fallback has no candidate in reach.
    assert res[1].suggestion is None


def test_case_insensitive_retired_match_needs_the_source_flag():
    from biobouncer._cache import Snapshot, cache_check
    from biobouncer._registry import Source

    def _source(suggest):
        return Source(
            key="fake",
            name="Fake",
            description="",
            pattern="[A-Za-z0-9]+",
            species_aware=False,
            version_aware=False,
            curie=None,
            normalize=None,
            cache=None,
            remote=None,
            suggest=suggest,
        )

    snapshot = Snapshot(frozenset({"KMT2A"}), {"MLL": "KMT2A"})
    assert cache_check(_source(None), "mll", snapshot) == (
        False,
        None,
        None,
        None,
        "not_found",
    )
    flagged = _source({"case_insensitive": True})
    assert cache_check(flagged, "mll", snapshot) == (
        False,
        None,
        "KMT2A",
        "replaced",
        "not_current",
    )
    aliased = Snapshot(frozenset({"KMT2A"}), {"MLL": "KMT2A"}, frozenset({"MLL"}))
    assert cache_check(flagged, "mll", aliased)[2:] == ("KMT2A", "alias", "not_current")


def test_default_version_uses_natural_order(tmp_path):
    for version in ("3.9.0", "3.10.0", "2026-01-01", "2026-07-07"):
        _install(tmp_path, "mondo", version, ["MONDO:0005148"])
    res = biobouncer.check_id("MONDO:0005148", "mondo", how="cache")[0]
    assert res.version == "2026-07-07"
    for version in ("3.9.0", "3.10.0"):
        _install(tmp_path, "efo", version, ["EFO:0000001"])
    res = biobouncer.check_id("EFO:0000001", "efo", how="cache")[0]
    assert res.version == "3.10.0"


def test_natural_compare_rules():
    from biobouncer._cache import _natural_compare

    assert _natural_compare("3.9.0", "3.10.0") < 0
    assert _natural_compare("2026-01-01", "2026-07-07") < 0
    assert _natural_compare("1.2", "1.2.1") < 0  # fewer runs is older
    assert _natural_compare("v2", "v10") < 0
    assert _natural_compare("a", "b") < 0
    # Equal as numbers: plain code-point order breaks the tie.
    assert _natural_compare("2026-07-07", "2026-7-7") < 0
    assert _natural_compare("x", "x") == 0


@pytest.mark.parametrize("version", [None, "2026-01-01"])
def test_cache_mode_on_a_builderless_source_names_the_modes(version):
    error = MissingSnapshotError if version else biobouncer.MissingVersionError
    with pytest.raises(error) as excinfo:
        biobouncer.check_id("COSV1", "cosmic", how="cache", version=version)
    message = str(excinfo.value)
    assert "Cache mode is not available for 'cosmic'" in message
    assert "Supported modes: pattern." in message
    assert "pull(" not in message
    with pytest.raises(biobouncer.MissingVersionError, match="pattern, remote"):
        biobouncer.check_id("4HHB", "pdb", how="cache")


def test_builder_source_still_suggests_pull():
    with pytest.raises(MissingSnapshotError, match=r"Run biobouncer\.pull\(\)"):
        biobouncer.check_id("HP:0000001", "hp", how="cache", version="2099-01-01")


def test_snapshot_is_parsed_once_and_reloaded_when_it_changes(tmp_path):
    from biobouncer._cache import load_snapshot

    _install(tmp_path, "mondo", "t1", ["MONDO:0005148"])
    first = load_snapshot("mondo", "t1")
    assert load_snapshot("mondo", "t1") is first
    _install(tmp_path, "mondo", "t1", ["MONDO:0005148", "MONDO:0007739"])
    second = load_snapshot("mondo", "t1")
    assert second is not first
    assert "MONDO:0007739" in second.ids


def test_each_unique_input_is_checked_once(monkeypatch):
    import biobouncer.core as core

    calls = []
    real = core.cache_check

    def _counting(source, s, snapshot):
        calls.append(s)
        return real(source, s, snapshot)

    monkeypatch.setattr(core, "cache_check", _counting)
    res = biobouncer.check_id(["Trp53"] * 50 + ["TP53"], "hgnc", how="cache")
    assert sorted(calls) == ["TP53", "Trp53"]
    assert len(res) == 51
    assert all(r.suggestion == "TP53" for r in res[:50])
    assert res[50].valid is True
