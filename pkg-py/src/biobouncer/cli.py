"""Command-line interface for biobouncer.

Installed as the ``biobouncer`` command. It validates identifiers from arguments,
files, or standard input, and exits non-zero if any input is invalid, so it
drops into shell pipelines and CI checks.

Examples:
    biobouncer check --source mondo MONDO:0005148 mondo:5148
    biobouncer check --source mondo --file ids.txt
    cat ids.txt | biobouncer check --source mondo
    biobouncer sources
    biobouncer info --source mondo
    biobouncer snapshots
    biobouncer pull --source mondo
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import warnings

from . import (
    RemoteError,
    SpeciesIgnoredWarning,
    __version__,
    cache_dir,
    check_id,
    pull,
    snapshots,
    source_info,
    sources,
)
from .schema import SCHEMA_VERSION, result_dict, summarize

_MODES = ("pattern", "cache", "remote", "existence")


class _InputError(Exception):
    """An input file or stream that cannot be read; the CLI exits 2."""


def _read_stdin() -> str:
    """Read all of stdin as UTF-8, dropping a byte order mark.

    The bytes are decoded here, so the console code page never decides how the
    ids are read. A replaced ``sys.stdin`` with no byte buffer is read as text.
    """
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is None:
        return sys.stdin.read()
    try:
        return buffer.read().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _InputError("standard input is not UTF-8 text") from exc


def _read_file(path: str) -> str:
    """Read an input file as UTF-8, dropping a byte order mark."""
    if os.path.isdir(path):
        raise _InputError(f"cannot read {path}: it is a directory")
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return handle.read()
    except UnicodeDecodeError as exc:
        raise _InputError(f"cannot read {path}: it is not UTF-8 text") from exc
    except OSError as exc:
        raise _InputError(f"cannot read {path}: {exc.strerror or exc}") from exc


def _gather_ids(args: argparse.Namespace) -> list[str]:
    """Collect ids from positional arguments, files, and stdin, in that order."""
    ids: list[str] = list(args.ids)
    for path in args.file or []:
        text = _read_stdin() if path == "-" else _read_file(path)
        ids += [line.strip() for line in text.splitlines() if line.strip()]
    # Read piped stdin only when nothing else was given, and never from a tty.
    if not ids and not args.file:
        try:
            if not sys.stdin.isatty():
                ids += [
                    line.strip() for line in _read_stdin().splitlines() if line.strip()
                ]
        except (OSError, ValueError):
            pass
    return ids


def _print_check(results, fmt: str, invalid_only: bool) -> None:
    rows = [r for r in results if not r.valid] if invalid_only else results
    if fmt == "json":
        # One versioned envelope: the schema version, the counts over the whole
        # batch, then the (possibly filtered) rows. The per-result dict carries
        # every field, including version and species, through the shared schema.
        envelope = {
            "schema_version": SCHEMA_VERSION,
            "summary": summarize(results),
            "results": [result_dict(r) for r in rows],
        }
        print(json.dumps(envelope, indent=2))
        return
    if fmt == "tsv":
        print("input\tvalid\tnormalized\tsuggestion\tsuggestion_kind\treason\terror")
        for r in rows:
            valid = "" if r.valid is None else str(r.valid).lower()
            print(
                f"{r.input}\t{valid}\t{r.normalized or ''}\t"
                f"{r.suggestion or ''}\t{r.suggestion_kind or ''}\t"
                f"{r.reason or ''}\t{r.error or ''}"
            )
        return
    for r in rows:
        if r.valid is None and r.error is not None:
            print(f"ERR   {r.input}  ({r.error})")
            continue
        mark = "ok  " if r.valid else "FAIL"
        extra = ""
        if r.valid and r.normalized and r.normalized != r.input:
            extra = f"  -> {r.normalized}"
        elif r.valid is False:
            extra = f"  {r.reason}"
            if r.suggestion:
                extra += f"; did you mean {r.suggestion}? ({r.suggestion_kind})"
        print(f"{mark}  {r.input}{extra}")


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        ids = _gather_ids(args)
    except _InputError as exc:
        print(f"biobouncer check: {exc}", file=sys.stderr)
        return 2
    if not ids:
        print("biobouncer check: no identifiers given", file=sys.stderr)
        return 2
    # Check the whole batch even when a remote id is unreachable: an
    # indeterminate id is reported and the run exits 3, so the determinate
    # verdicts are never lost to one failure.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", SpeciesIgnoredWarning)
        results = check_id(
            ids,
            source_db=args.source,
            how=args.how,
            species=args.species,
            version=args.version,
            refresh=args.refresh,
            on_error="indeterminate",
        )
    for warning in caught:
        if issubclass(warning.category, SpeciesIgnoredWarning):
            print(f"biobouncer check: warning: {warning.message}", file=sys.stderr)
        else:
            warnings.warn_explicit(
                warning.message, warning.category, warning.filename, warning.lineno
            )
    _print_check(results, args.format, args.invalid_only)
    n_invalid = sum(r.valid is False for r in results)
    n_error = sum(r.error is not None for r in results)
    # The mode that answered: existence mode reports cache, remote, or pattern.
    mode = results[0].how if results else args.how
    if not args.quiet:
        if n_invalid:
            print(
                f"{n_invalid} of {len(results)} invalid for {args.source} "
                f"({mode} mode)",
                file=sys.stderr,
            )
        if n_error:
            print(
                f"{n_error} of {len(results)} could not be checked for "
                f"{args.source} ({mode} mode)",
                file=sys.stderr,
            )
    if n_error:
        return 3
    return 1 if n_invalid else 0


def _cmd_sources(args: argparse.Namespace) -> int:
    for key in sources():
        print(key)
    return 0


def _cmd_info(args: argparse.Namespace) -> int:
    rows = source_info()
    if args.source:
        rows = [r for r in rows if r["key"] == args.source]
        if not rows:
            print(f"biobouncer info: unknown source {args.source!r}", file=sys.stderr)
            return 2
    if args.format == "json":
        print(json.dumps(rows, indent=2))
        return 0
    print("key\tname\texample\tmodes\tspecies_aware")
    for r in rows:
        print(
            f"{r['key']}\t{r['name']}\t{r['example']}\t"
            f"{','.join(r['modes'])}\t{str(r['species_aware']).lower()}"
        )
    return 0


def _cmd_snapshots(args: argparse.Namespace) -> int:
    rows = snapshots()
    if args.format == "json":
        print(json.dumps({"cache_dir": str(cache_dir()), "snapshots": rows}, indent=2))
        return 0
    print(f"cache dir: {cache_dir()}")
    if not rows:
        print("no snapshots installed")
        return 0
    print("source\tversion\tn_ids\tlocation")
    for r in rows:
        print(f"{r['source']}\t{r['version']}\t{r['n_ids']}\t{r['location']}")
    return 0


def _cmd_pull(args: argparse.Namespace) -> int:
    # pull() prints its own progress and writes the snapshot; a missing builder or
    # version raises a ValueError that main() turns into exit 2.
    try:
        pull(args.source, version=args.version, quiet=args.quiet)
    except OSError as exc:  # a download or write failure (network, timeout, disk)
        print(f"biobouncer: download failed: {exc}", file=sys.stderr)
        return 3
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="biobouncer",
        description="Validate biological identifiers from the command line.",
    )
    parser.add_argument(
        "--version", action="version", version=f"biobouncer {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="validate identifiers against a source")
    check.add_argument("ids", nargs="*", help="identifiers to check")
    check.add_argument("-s", "--source", required=True, help="source key, e.g. mondo")
    check.add_argument("--how", choices=_MODES, default="pattern", help="checking mode")
    check.add_argument(
        "--species", default=None, help="species name, common name, or taxon id"
    )
    check.add_argument("--version", dest="version", default=None, help="source version")
    check.add_argument(
        "--refresh",
        action="store_true",
        help="re-fetch remote checks, ignoring any cached response",
    )
    check.add_argument(
        "-f",
        "--file",
        action="append",
        help="read ids from a file, one per line; - for stdin",
    )
    check.add_argument(
        "--format",
        choices=("text", "tsv", "json"),
        default="text",
        help="output format",
    )
    check.add_argument(
        "--invalid-only", action="store_true", help="print only invalid inputs"
    )
    check.add_argument(
        "-q", "--quiet", action="store_true", help="suppress the summary line"
    )
    check.set_defaults(func=_cmd_check)

    src = sub.add_parser("sources", help="list available source keys")
    src.set_defaults(func=_cmd_sources)

    info = sub.add_parser("info", help="show source metadata (example id and modes)")
    info.add_argument("-s", "--source", default=None, help="limit to one source")
    info.add_argument(
        "--format", choices=("tsv", "json"), default="tsv", help="output format"
    )
    info.set_defaults(func=_cmd_info)

    snaps = sub.add_parser("snapshots", help="list installed cache snapshots")
    snaps.add_argument(
        "--format", choices=("tsv", "json"), default="tsv", help="output format"
    )
    snaps.set_defaults(func=_cmd_snapshots)

    pull_cmd = sub.add_parser("pull", help="download a cache snapshot for a source")
    pull_cmd.add_argument(
        "-s", "--source", required=True, help="source key, e.g. mondo"
    )
    pull_cmd.add_argument(
        "--version", dest="version", default=None, help="snapshot version label"
    )
    pull_cmd.add_argument(
        "-q", "--quiet", action="store_true", help="suppress progress messages"
    )
    pull_cmd.set_defaults(func=_cmd_pull)

    return parser


def _utf8_output() -> None:
    """Write stdout and stderr as UTF-8, whatever the console code page is.

    On Windows a redirected stream defaults to the ANSI code page, which cannot
    encode many ids and would stop the run with an encoding error.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors=stream.errors)
        except (ValueError, OSError):  # pragma: no cover - a stream that refuses
            pass


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns a process exit code.

    Codes: 0 all valid, 1 some invalid, 2 a usage or lookup error (unknown
    source, missing snapshot, bad argument, an input file that cannot be read),
    3 a remote failure (a network error or a source API that gave no definite
    answer).
    """
    _utf8_output()
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RemoteError as exc:
        print(f"biobouncer: {exc}", file=sys.stderr)
        return 3
    except (ValueError, FileNotFoundError) as exc:
        print(f"biobouncer: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
