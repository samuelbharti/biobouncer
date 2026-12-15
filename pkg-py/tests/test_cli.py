"""Behavior of the biobouncer command-line interface."""

import json

import pytest

from biobouncer.cli import main


def test_check_all_valid_exits_zero(capsys):
    code = main(["check", "-s", "mondo", "MONDO:0005148", "MONDO:0018076"])
    assert code == 0
    out = capsys.readouterr().out
    assert "MONDO:0005148" in out


def test_check_with_invalid_exits_one(capsys):
    code = main(["check", "-s", "mondo", "MONDO:0005148", "mondo:5148"])
    assert code == 1
    captured = capsys.readouterr()
    assert "FAIL" in captured.out
    assert "did you mean MONDO:0005148" in captured.out
    assert "1 of 2 invalid" in captured.err


def test_check_json_format(capsys):
    code = main(["check", "-s", "mondo", "--format", "json", "-q", "mondo:5148"])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == "3"
    assert payload["summary"] == {
        "total": 1,
        "valid": 0,
        "invalid": 1,
        "repairable": 1,
        "missing": 0,
        "indeterminate": 0,
    }
    row = payload["results"][0]
    assert row["input"] == "mondo:5148"
    assert row["valid"] is False
    assert row["suggestion"] == "MONDO:0005148"
    assert row["suggestion_kind"] == "format"
    assert row["reason"] == "malformed"
    # The schema carries every field, version and species included.
    assert "version" in row
    assert "species" in row


def test_check_json_carries_version_and_species(capsys):
    code = main(
        [
            "check",
            "-s",
            "mondo",
            "--how",
            "cache",
            "--version",
            "sample",
            "--format",
            "json",
            "-q",
            "MONDO:0005148",
        ]
    )
    assert code == 0
    row = json.loads(capsys.readouterr().out)["results"][0]
    assert row["version"] == "sample"
    assert row["how"] == "cache"


def test_check_text_names_the_reason(capsys):
    code = main(["check", "-s", "mondo", "-q", "mondo:5148", "GO:0006915"])
    assert code == 1
    assert capsys.readouterr().out.splitlines() == [
        "FAIL  mondo:5148  malformed; did you mean MONDO:0005148? (format)",
        "FAIL  GO:0006915  wrong_prefix",
    ]


def test_check_tsv_has_a_reason_column(capsys):
    code = main(["check", "-s", "mondo", "--format", "tsv", "-q", "GO:0006915"])
    assert code == 1
    header, row = capsys.readouterr().out.splitlines()
    assert header.split("\t") == [
        "input",
        "valid",
        "normalized",
        "suggestion",
        "suggestion_kind",
        "reason",
        "error",
    ]
    assert row.split("\t") == ["GO:0006915", "false", "", "", "", "wrong_prefix", ""]


def test_check_invalid_only(capsys):
    code = main(
        ["check", "-s", "mondo", "--invalid-only", "-q", "MONDO:0005148", "mondo:5148"]
    )
    assert code == 1
    out = capsys.readouterr().out
    assert "mondo:5148" in out
    assert "MONDO:0005148\n" not in out  # the valid one is not printed


def test_check_reads_file(tmp_path, capsys):
    path = tmp_path / "ids.txt"
    path.write_text("MONDO:0005148\n\nmondo:5148\n", encoding="utf-8")
    code = main(["check", "-s", "mondo", "-f", str(path)])
    assert code == 1
    assert "1 of 2 invalid" in capsys.readouterr().err


def test_check_no_ids_exits_two(capsys):
    # No positional ids and stdin is a captured non-readable stream in pytest.
    code = main(["check", "-s", "mondo"])
    assert code == 2
    assert "no identifiers" in capsys.readouterr().err


def test_check_unknown_source_exits_two(capsys):
    code = main(["check", "-s", "not_a_source", "X"])
    assert code == 2
    assert "Unknown source_db" in capsys.readouterr().err


def test_check_unknown_species_exits_two(capsys):
    code = main(["check", "-s", "ensembl", "--species", "platypus", "ENSG00000139618"])
    assert code == 2
    assert "Unknown species 'platypus' for 'ensembl'" in capsys.readouterr().err


def test_check_common_species_name(capsys):
    code = main(["check", "-s", "ensembl", "--species", "mouse", "ENSMUSG00000059552"])
    assert code == 0


def test_check_prints_the_species_warning_as_one_line(capsys):
    code = main(["check", "-s", "mondo", "--species", "human", "MONDO:0005148"])
    assert code == 0
    err = capsys.readouterr().err
    assert err == (
        "biobouncer check: warning: The species argument is ignored for 'mondo', "
        "which does not check species.\n"
    )


def test_sources_lists_keys(capsys):
    code = main(["sources"])
    assert code == 0
    keys = capsys.readouterr().out.split()
    assert "mondo" in keys
    assert keys == sorted(keys)


def test_info_json_for_one_source(capsys):
    code = main(["info", "-s", "mondo", "--format", "json"])
    assert code == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["key"] == "mondo"
    assert rows[0]["example"] == "MONDO:0005148"
    assert rows[0]["modes"] == ["pattern", "cache", "remote"]


def test_info_unknown_source_exits_two(capsys):
    code = main(["info", "-s", "not_a_source"])
    assert code == 2


def test_missing_subcommand_errors():
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_refresh_flag_threads_to_the_core(monkeypatch):
    seen = {}

    def _fake_check_id(
        ids, source_db, how, species, version, refresh, on_error="raise"
    ):
        seen["refresh"] = refresh
        return []

    monkeypatch.setattr("biobouncer.cli.check_id", _fake_check_id)
    main(["check", "-s", "mondo", "--how", "remote", "--refresh", "X"])
    assert seen["refresh"] is True
    main(["check", "-s", "mondo", "--how", "remote", "X"])
    assert seen["refresh"] is False


def test_remote_mode_all_valid_exits_zero(monkeypatch, tmp_path):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    import biobouncer._remote as remote

    def _present(url, timeout=30):
        return 200, {"page": {"totalElements": 1}}

    monkeypatch.setattr(remote, "_http_get", _present)
    code = main(["check", "-s", "mondo", "--how", "remote", "-q", "MONDO:0005148"])
    assert code == 0


def test_remote_network_failure_exits_three(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    import biobouncer._remote as remote

    def _boom(url, timeout=30):
        raise remote.RemoteError("connection refused")

    monkeypatch.setattr(remote, "_http_get", _boom)
    code = main(["check", "-s", "mondo", "--how", "remote", "MONDO:0005148"])
    assert code == 3  # distinct from 1 (some invalid) and 2 (usage)
    captured = capsys.readouterr()
    # The id is reported as ERR with the reason, and a summary counts it.
    assert "ERR" in captured.out
    assert "connection refused" in captured.out
    assert "could not be checked" in captured.err


def test_snapshots_lists_bundled(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    code = main(["snapshots"])
    assert code == 0
    out = capsys.readouterr().out
    assert "cache dir:" in out
    assert "mondo" in out  # a bundled sample snapshot
    assert "sample" in out


def test_snapshots_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    code = main(["snapshots", "--format", "json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["cache_dir"]
    assert "mondo" in {row["source"] for row in payload["snapshots"]}


def test_pull_no_builder_exits_two(capsys):
    code = main(["pull", "-s", "ensembl"])
    assert code == 2  # no download builder for this source
    assert "No snapshot builder" in capsys.readouterr().err


def test_pull_download_failure_exits_three(monkeypatch, capsys):
    def _boom(source, version=None, quiet=False):
        raise OSError("network down")

    monkeypatch.setattr("biobouncer.cli.pull", _boom)
    code = main(["pull", "-s", "mondo"])
    assert code == 3
    assert "download failed" in capsys.readouterr().err


def test_transport_failure_exits_three(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("BIOBOUNCER_CACHE_DIR", str(tmp_path))
    import http.client

    import biobouncer._remote as remote

    def _urlopen(request, timeout=30):
        raise http.client.IncompleteRead(b"", 10)

    monkeypatch.setattr(remote.urllib.request, "urlopen", _urlopen)
    monkeypatch.setattr(remote, "_BACKOFF_BASE", 0.0)
    code = main(["check", "-s", "mondo", "--how", "remote", "MONDO:0005148"])
    assert code == 3
    assert "IncompleteRead" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["directory", "missing"])
def test_unreadable_input_file_exits_two_with_one_line(tmp_path, capsys, kind):
    path = tmp_path if kind == "directory" else tmp_path / "nope.txt"
    code = main(["check", "-s", "mondo", "-f", str(path)])
    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("biobouncer")
    assert len(err.strip().splitlines()) == 1
    assert "Traceback" not in err


def test_non_utf8_input_file_exits_two(tmp_path, capsys):
    path = tmp_path / "ids.txt"
    path.write_bytes("MONDO:0005148\n".encode("utf-16"))
    assert main(["check", "-s", "mondo", "-f", str(path)]) == 2
    assert "not UTF-8" in capsys.readouterr().err


def test_input_file_with_a_byte_order_mark(tmp_path, capsys):
    path = tmp_path / "ids.txt"
    path.write_bytes("\ufeffMONDO:0005148\nMONDO:0018076\n".encode())
    assert main(["check", "-s", "mondo", "-q", "-f", str(path)]) == 0
    out = capsys.readouterr().out
    assert "\ufeff" not in out


def test_piped_stdin_is_read_as_utf8(monkeypatch, capsys):
    import io

    stdin = io.TextIOWrapper(io.BytesIO("\ufeffMONDO:0005148\n".encode()), "cp1252")
    monkeypatch.setattr("sys.stdin", stdin)
    assert main(["check", "-s", "mondo", "-q"]) == 0
    assert "ok    MONDO:0005148" in capsys.readouterr().out


def test_output_is_utf8_whatever_the_console_code_page(monkeypatch):
    import io

    raw = io.BytesIO()
    stdout = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr("sys.stdout", stdout)
    code = main(["check", "-s", "hgnc", "-q", "TP53α"])
    stdout.flush()
    assert code == 1
    assert "TP53α" in raw.getvalue().decode("utf-8")
