"""Bounded concurrency and per-host politeness for remote checks."""

import pytest

import biobouncer
import biobouncer._remote as remote


def _stub(present):
    """An OLS-style _http_get stub where only ids in ``present`` exist."""

    def _http_get(url, timeout=30):
        ident = url.split("obo_id=")[-1]
        if ident in present:
            return 200, {"page": {"totalElements": 1}}
        return 404, None

    return _http_get


def test_max_workers_reads_the_env(monkeypatch):
    monkeypatch.delenv("BIOBOUNCER_REMOTE_WORKERS", raising=False)
    assert remote._max_workers() == 1
    monkeypatch.setenv("BIOBOUNCER_REMOTE_WORKERS", "8")
    assert remote._max_workers() == 8
    monkeypatch.setenv("BIOBOUNCER_REMOTE_WORKERS", "0")
    assert remote._max_workers() == 1  # clamped to at least one
    monkeypatch.setenv("BIOBOUNCER_REMOTE_WORKERS", "junk")
    assert remote._max_workers() == 1


def test_concurrent_resolution_preserves_order_and_verdicts(monkeypatch, tmp_path):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("BIOBOUNCER_REMOTE_WORKERS", "4")
    ids = [f"MONDO:{i:07d}" for i in range(20)]
    present = set(ids[::2])  # every other id exists
    monkeypatch.setattr(remote, "_http_get", _stub(present))
    res = biobouncer.check_id(ids, source_db="mondo", how="remote")
    assert [r.input for r in res] == ids  # completion order does not leak in
    assert [r.valid for r in res] == [r.input in present for r in res]


def test_concurrent_matches_sequential(monkeypatch, tmp_path):
    ids = [f"MONDO:{i:07d}" for i in range(12)]
    present = {ids[0], ids[3], ids[7], ids[11]}
    monkeypatch.setattr(remote, "_http_get", _stub(present))

    def _verdicts():
        return [r.valid for r in biobouncer.check_id(ids, "mondo", how="remote")]

    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path / "seq"))
    monkeypatch.setenv("BIOBOUNCER_REMOTE_WORKERS", "1")
    sequential = _verdicts()
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path / "conc"))
    monkeypatch.setenv("BIOBOUNCER_REMOTE_WORKERS", "8")
    concurrent = _verdicts()
    assert sequential == concurrent


def test_ncbi_is_rate_limited_other_hosts_are_not():
    assert remote._min_interval_for("eutils.ncbi.nlm.nih.gov") > 0
    assert remote._min_interval_for("api.ncbi.nlm.nih.gov") > 0
    assert remote._min_interval_for("www.ebi.ac.uk") == 0.0


def test_ncbi_key_raises_the_rate_for_eutils_only():
    # E-utilities allows ten requests a second for a request that carries the
    # key; three a second otherwise.
    anonymous = remote._min_interval_for("eutils.ncbi.nlm.nih.gov")
    keyed = remote._min_interval_for("eutils.ncbi.nlm.nih.gov", keyed=True)
    assert anonymous == pytest.approx(1 / 3)
    assert keyed == pytest.approx(0.1)
    # The dbSNP Variation API does not read the key, so it stays at three.
    assert remote._min_interval_for("api.ncbi.nlm.nih.gov", keyed=True) == (
        pytest.approx(1 / 3)
    )


def test_rate_limit_reads_the_key_from_the_url(monkeypatch):
    seen = []
    monkeypatch.setattr(
        remote, "_min_interval_for", lambda host, keyed=False: seen.append(keyed) or 0
    )
    remote._rate_limit("https://eutils.ncbi.nlm.nih.gov/x?db=a&api_key=k")
    remote._rate_limit("https://eutils.ncbi.nlm.nih.gov/x?db=a")
    remote._rate_limit("https://api.ncbi.nlm.nih.gov/variation/v0/refsnp/1")
    assert seen == [True, False, False]


def test_dbsnp_url_never_carries_the_key(monkeypatch):
    monkeypatch.setenv("NCBI_API_KEY", "secret")
    from biobouncer._registry import get_source

    url = remote._dbsnp_url(get_source("dbsnp"), "rs7412")
    assert "api_key" not in url


def test_progress_is_a_noop_when_not_enabled():
    # A sequential or small or non-interactive run shows nothing.
    prog = remote._make_progress(1000, enabled=False)
    prog.update(1)
    prog.close()  # does not raise


def test_threads_writing_one_cache_file_do_not_collide(tmp_path):
    import threading

    from biobouncer._cache import _atomic_write_text

    target = tmp_path / "remote" / "x.json"
    barrier = threading.Barrier(8)
    errors = []

    def _write(n):
        try:
            barrier.wait(timeout=5)
            for _ in range(5):
                _atomic_write_text(target, f"payload {n}\n")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_write, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert target.read_text(encoding="utf-8").startswith("payload ")
    assert [p.name for p in target.parent.iterdir()] == ["x.json"]  # no temp left
