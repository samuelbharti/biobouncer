"""Cache mode: offline existence checks against a pinned snapshot of valid ids."""

from __future__ import annotations

import contextlib
import functools
import gzip
import os
import random
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import platformdirs

from ._fuzzy import fuzzy_index, fuzzy_suggest
from ._pattern import _suggest, matches
from ._registry import Source, get_source


class MissingVersionError(ValueError):
    """Raised when no version is given and none can be found.

    Cache mode raises it when no snapshot is installed to default to. ``pull()``
    raises it when the download names no version and the source sets no
    ``default_version``.
    """


class MissingSnapshotError(FileNotFoundError):
    """Raised when no snapshot is installed for a (source, version)."""


def cache_dir() -> Path:
    """Directory where downloaded snapshots are stored.

    Set the ``BIOBOUNCER_CACHE_DIR`` environment variable to override the default.
    """
    override = os.environ.get("BIOBOUNCER_CACHE_DIR")
    if override:
        return Path(override)
    return Path(platformdirs.user_cache_dir("biobouncer"))


def _atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Write ``text`` to ``path`` atomically.

    Write to a temporary file in the same directory, then replace the target in
    one step with ``os.replace``. A crash or a concurrent reader never sees a
    half-written file, so a truncated snapshot or cache cannot silently report
    valid ids as invalid. The temporary name comes from ``tempfile.mkstemp``, so
    two threads (or processes) writing the same target never share a temporary
    file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(text)
        _replace_with_retry(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


_REPLACE_ATTEMPTS = 20


def _replace_with_retry(src: str, dst: Path) -> None:
    """``os.replace`` that retries briefly when Windows reports the target busy.

    On Windows a replace fails with ``PermissionError`` while another thread
    holds the target open or is replacing it at the same moment. The writes are
    whole files, so retrying after a short pause is safe. The pause has a random
    part so threads that collided once do not collide again in step; the
    attempts together wait about one second at most.
    """
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt + 1 == _REPLACE_ATTEMPTS:
                raise
            time.sleep(random.uniform(0.002, 0.1))


def _bundled_root():
    return files("biobouncer") / "_data" / "snapshots"


def _ids_from_text(text: str) -> set[str]:
    return {line.strip() for line in text.splitlines() if line.strip()}


def _read_snapshot(res) -> str:
    """Read a snapshot resource, transparently decompressing a ``.gz`` file."""
    data = res.read_bytes()
    if res.name.endswith(".gz"):
        data = gzip.decompress(data)
    return data.decode("utf-8")


def _find_snapshot(source_db: str, version: str, suffix: str):
    """Locate a snapshot file, plain or gzipped, user cache before bundled.

    ``suffix`` is ``".txt"`` for the id set or ``".retired.tsv"`` for the retired
    map. Returns a path-like (a filesystem ``Path`` or a package resource) or
    ``None`` when neither form is installed.
    """
    _validate_version(version)
    user = cache_dir() / source_db
    for ext in (suffix, suffix + ".gz"):
        candidate = user / f"{version}{ext}"
        if candidate.is_file():
            return candidate
    bundled = _bundled_root() / source_db
    for ext in (suffix, suffix + ".gz"):
        candidate = bundled / f"{version}{ext}"
        if candidate.is_file():
            return candidate
    return None


def _strip_snapshot_ext(name: str) -> str | None:
    """Return the version for an id-snapshot filename, or ``None`` if it is not one."""
    if name.endswith(".txt.gz"):
        return name[: -len(".txt.gz")]
    if name.endswith(".txt"):
        return name[: -len(".txt")]
    return None


def _snapshot_text(source_db: str, version: str) -> str | None:
    res = _find_snapshot(source_db, version, ".txt")
    return _read_snapshot(res) if res is not None else None


def _retired_text(source_db: str, version: str) -> str | None:
    res = _find_snapshot(source_db, version, ".retired.tsv")
    return _read_snapshot(res) if res is not None else None


def _parse_retired(text: str) -> dict[str, str]:
    """Parse ``retired<TAB>successor`` lines; a line with no successor maps to ""."""
    mapping: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = line.split("\t")
        mapping[fields[0]] = fields[1] if len(fields) > 1 else ""
    return mapping


def _snapshot_retired(source_db: str, version: str) -> dict[str, str]:
    """Map retired id to successor from the ``<version>.retired.tsv`` sidecar.

    Each non-blank line is a retired id and its successor separated by a tab. A
    line with no successor maps to an empty string. No sidecar yields an empty
    map.
    """
    text = _retired_text(source_db, version)
    if text is None:
        return {}
    return _parse_retired(text)


class Snapshot:
    """One parsed snapshot: the id set, the retired map, and lookup indexes.

    The fuzzy length index and the case-folded retired index are built on first
    use. Instances are shared between calls through the snapshot memo, so every
    field is read-only.
    """

    def __init__(self, ids: frozenset[str], retired: dict[str, str]) -> None:
        self.ids = ids
        self.retired = retired
        self._fuzzy: dict[int, list[str]] | None = None
        self._retired_folded: dict[str, frozenset[str]] | None = None

    def fuzzy_index(self) -> dict[int, list[str]]:
        """The ids bucketed by length, for fuzzy suggestions."""
        if self._fuzzy is None:
            self._fuzzy = fuzzy_index(self.ids)
        return self._fuzzy

    def retired_folded(self) -> dict[str, frozenset[str]]:
        """Each lowercase retired key mapped to the successors of its spellings."""
        if self._retired_folded is None:
            folded: dict[str, set[str]] = {}
            for old, successor in self.retired.items():
                folded.setdefault(old.lower(), set()).add(successor)
            self._retired_folded = {k: frozenset(v) for k, v in folded.items()}
        return self._retired_folded


# Parsed snapshots, keyed by (source, version, id file, retired file), where each
# file is identified by its path, modification time, and size. A changed or
# replaced file gets a new key, so a fresh pull() is picked up at once.
_MEMO_MAX = 32
_memo: OrderedDict[tuple, Snapshot] = OrderedDict()
_memo_lock = threading.Lock()


def _file_signature(res) -> tuple | None:
    """``(path, mtime_ns, size)`` for a snapshot file, or None if it has no stat."""
    try:
        st = os.stat(res)
    except (TypeError, OSError):
        return None
    return (os.fspath(res), st.st_mtime_ns, st.st_size)


def _build_snapshot(ids_res, retired_res) -> Snapshot:
    ids = frozenset(_ids_from_text(_read_snapshot(ids_res)))
    retired = _parse_retired(_read_snapshot(retired_res)) if retired_res else {}
    return Snapshot(ids, retired)


def load_snapshot(source_db: str, version: str) -> Snapshot | None:
    """The parsed snapshot for ``(source_db, version)``, or None if not installed.

    The parsed result is memoized per source, version, and file signature, so a
    repeated call (a loop over ``is_valid_id``, a validator per row) reads and
    parses the files once.
    """
    ids_res = _find_snapshot(source_db, version, ".txt")
    if ids_res is None:
        return None
    retired_res = _find_snapshot(source_db, version, ".retired.tsv")
    ids_sig = _file_signature(ids_res)
    retired_sig = () if retired_res is None else _file_signature(retired_res)
    if ids_sig is None or retired_sig is None:
        return _build_snapshot(ids_res, retired_res)
    key = (source_db, version, ids_sig, retired_sig)
    with _memo_lock:
        snapshot = _memo.get(key)
        if snapshot is not None:
            _memo.move_to_end(key)
            return snapshot
    snapshot = _build_snapshot(ids_res, retired_res)
    with _memo_lock:
        _memo[key] = snapshot
        _memo.move_to_end(key)
        while len(_memo) > _MEMO_MAX:
            _memo.popitem(last=False)
    return snapshot


def _snapshot_versions(source_db: str) -> list[str]:
    versions: set[str] = set()
    user = cache_dir() / source_db
    if user.is_dir():
        for p in user.iterdir():
            version = _strip_snapshot_ext(p.name)
            if version is not None:
                versions.add(version)
    bundled = _bundled_root() / source_db
    if bundled.is_dir():
        for c in bundled.iterdir():
            version = _strip_snapshot_ext(c.name)
            if version is not None:
                versions.add(version)
    return sorted(versions)


_VERSION_RUNS = re.compile("[0-9]+|[^0-9]+")


def _natural_compare(a: str, b: str) -> int:
    """Compare two version strings with digit runs read as numbers.

    Each version splits into runs of ASCII digits and runs of other characters.
    Runs are compared left to right: two digit runs by numeric value, any other
    pair by code point. When one version runs out of runs first, it is the
    older. A tie (``2026-7-7`` and ``2026-07-07``) falls back to plain
    code-point order of the whole strings.
    """
    runs_a, runs_b = _VERSION_RUNS.findall(a), _VERSION_RUNS.findall(b)
    for x, y in zip(runs_a, runs_b, strict=False):
        if x == y:
            continue
        if x[0].isascii() and x[0].isdigit() and y[0].isascii() and y[0].isdigit():
            if int(x) != int(y):
                return -1 if int(x) < int(y) else 1
            continue
        return -1 if x < y else 1
    if len(runs_a) != len(runs_b):
        return -1 if len(runs_a) < len(runs_b) else 1
    return (a > b) - (a < b)


_natural_key = functools.cmp_to_key(_natural_compare)


def default_cache_version(source_db: str, source: Source) -> str | None:
    """The snapshot version cache mode uses when the caller gives none.

    Prefers the source's pinned ``default_version`` when a snapshot for it is
    installed, then the newest installed non-sample version, then a bundled
    sample. Returns ``None`` when nothing is installed, so the caller can raise an
    actionable error. Newest is by natural order (``_natural_compare``), so
    ``3.10.0`` is newer than ``3.9.0`` and a later ISO-8601 date is newer.
    """
    installed = _snapshot_versions(source_db)
    if not installed:
        return None
    if source.default_version and source.default_version in installed:
        return source.default_version
    non_sample = [v for v in installed if v != "sample"]
    return max(non_sample or installed, key=_natural_key)


def _has_builder(source: Source) -> bool:
    """Whether ``pull()`` can build a snapshot for this source."""
    cache = source.cache
    return bool(cache) and cache.get("builder") in _BUILDERS


def _no_cache_message(source_db: str, source: Source) -> str:
    modes = ", ".join(m for m in source.modes() if m != "cache")
    return (
        f"Cache mode is not available for {source_db!r}: no snapshot is installed "
        f"and the source has no snapshot builder. Supported modes: {modes}."
    )


def missing_default_message(source_db: str, source: Source) -> str:
    """The error text when cache mode has no installed version to default to."""
    if not _has_builder(source):
        return _no_cache_message(source_db, source)
    return (
        f"No snapshot is installed for {source_db!r} to default to. "
        f"Pass a version or run biobouncer.pull({source_db!r})."
    )


def _missing_snapshot_message(source_db: str, version: str) -> str:
    source = get_source(source_db)
    available = _snapshot_versions(source_db)
    if not _has_builder(source):
        if not available:
            return _no_cache_message(source_db, source)
        return (
            f"No snapshot for {source_db!r} version {version!r}. Installed "
            f"versions: {', '.join(available)}. This source has no snapshot "
            "builder, so pull() cannot download one."
        )
    detail = (
        f"Installed versions: {', '.join(available)}."
        if available
        else "No snapshots are installed for this source."
    )
    return (
        f"No snapshot for {source_db!r} version {version!r}. {detail} "
        "Run biobouncer.pull() to download one."
    )


def require_snapshot(source_db: str, version: str) -> Snapshot:
    """The parsed snapshot, or ``MissingSnapshotError`` when it is not installed."""
    snapshot = load_snapshot(source_db, version)
    if snapshot is None:
        raise MissingSnapshotError(_missing_snapshot_message(source_db, version))
    return snapshot


def snapshot_set(source_db: str, version: str) -> frozenset[str]:
    return require_snapshot(source_db, version).ids


def _fuzzy_fallback(source: Source, s: str, snapshot: Snapshot) -> str | None:
    suggest = source.suggest or {}
    cfg = suggest.get("fuzzy")
    if not cfg:
        return None
    return fuzzy_suggest(
        s,
        snapshot.fuzzy_index(),
        int(cfg["max_distance"]),
        bool(suggest.get("case_insensitive")),
    )


def cache_check(
    source: Source, s: str, snapshot: Snapshot
) -> tuple[bool, str | None, str | None]:
    """Return ``(valid, normalized, suggestion)`` for one input that is not missing.

    A well-formed id in the snapshot is valid. Any other input is invalid, and
    its suggestion is the first of these rules that applies:

    1. The input is in the retired map: its successor, or none when the map
       gives no successor.
    2. The input is malformed and has a pattern repair (the case or padding fix
       pattern mode gives). A repair in the snapshot is the suggestion; a repair
       in the retired map gives its successor (or none).
    3. The source sets ``suggest.case_insensitive``: the retired keys equal to
       the input ignoring case, when they all point to one successor.
    4. Fuzzy matching, when the source configures ``suggest.fuzzy``.

    An id that differs from an approved one only by case stays invalid and merely
    suggests the approved spelling. It is not the id in the snapshot, so calling
    it valid would accept input the source does not define, and would stop an
    adapter flagging the cell.
    """
    if matches(source.pattern, s):
        if s in snapshot.ids:
            return True, s, None
        repair = None
    else:
        repair = _suggest(source, s)
    retired = snapshot.retired
    if s in retired:
        return False, None, retired[s] or None
    if repair is not None:
        if repair in snapshot.ids:
            return False, None, repair
        if repair in retired:
            return False, None, retired[repair] or None
    if (source.suggest or {}).get("case_insensitive"):
        successors = snapshot.retired_folded().get(s.lower())
        if successors is not None and len(successors) == 1:
            (successor,) = successors
            if successor:
                return False, None, successor
    return False, None, _fuzzy_fallback(source, s, snapshot)


def _snapshot_rows(base, location: str) -> list[dict]:
    rows: list[dict] = []
    if not base.is_dir():
        return rows
    for src_dir in sorted(base.iterdir(), key=lambda c: c.name):
        if not src_dir.is_dir():
            continue
        for f in sorted(src_dir.iterdir(), key=lambda c: c.name):
            version = _strip_snapshot_ext(f.name)
            if version is None:
                continue
            rows.append(
                {
                    "source": src_dir.name,
                    "version": version,
                    "n_ids": len(_ids_from_text(_read_snapshot(f))),
                    "location": location,
                }
            )
    return rows


def snapshots() -> list[dict]:
    """List installed snapshots, both cached and bundled."""
    return _snapshot_rows(cache_dir(), "cache") + _snapshot_rows(
        _bundled_root(), "bundled"
    )


_USER_AGENT = "biobouncer/0.1 (+https://github.com/samuelbharti/biobouncer)"


class NoBuilderError(ValueError):
    """Raised when a source has no snapshot builder."""


def _sanitize_version(raw: str) -> str:
    raw = raw.strip().removeprefix("releases/")
    return re.sub(r"[^A-Za-z0-9._-]", "-", raw)


class InvalidVersionError(ValueError):
    """Raised when a snapshot version could escape the snapshot directory."""


def _validate_version(version: str) -> str:
    """Reject a caller-supplied version that could traverse the filesystem.

    ``version`` is interpolated into a snapshot filename, so a value with a path
    separator or a ``..`` component is refused, so it cannot read or write
    outside the per-source snapshot folder. Legitimate versions (``sample``, a dated
    ``2026-07-07``) pass through unchanged.
    """
    if not version or "/" in version or "\\" in version or ".." in version:
        raise InvalidVersionError(f"Invalid snapshot version: {version!r}.")
    return version


def parse_obo(text: str, pattern: str) -> tuple[str | None, list[str], dict[str, str]]:
    """Extract (version, current ids, retired map) from OBO text.

    Only ``[Term]`` stanzas are read; ``[Typedef]`` and every other stanza are
    skipped. A term with ``is_obsolete: true`` is left out of the id set and goes
    into the retired map, with its first ``replaced_by`` as the successor, or an
    empty successor when it has none. Each ``alt_id`` of a current term maps to
    that term. An ``alt_id`` of an obsolete term maps to the term's successor and
    is left out when there is none.

    Only ids that match ``pattern`` are kept, both in the id set and as retired
    keys; a successor is kept as written. An id in the current set is never
    retired, and when a retired id appears twice the first in file order wins.
    Ids and retired keys are sorted by Unicode code point, so R and Python write
    byte-identical snapshots.
    """
    version: str | None = None
    terms: list[dict] = []
    term: dict | None = None
    for line in text.splitlines():
        if version is None and line.startswith("data-version:"):
            version = _sanitize_version(line[len("data-version:") :]) or None
            continue
        stripped = line.strip()
        if stripped.startswith("["):
            term = None
            if stripped == "[Term]":
                term = {"id": None, "obsolete": False, "replaced_by": [], "alt_id": []}
                terms.append(term)
            continue
        if term is None:
            continue
        tag, sep, value = stripped.partition(":")
        if not sep:
            continue
        # A value ends at a " !" comment, as in "is_a: GO:0008150 ! biological_process".
        value = re.sub(r"\s+!.*$", "", value.strip())
        if tag == "id" and term["id"] is None:
            term["id"] = value
        elif tag == "is_obsolete":
            term["obsolete"] = value == "true"
        elif tag in ("replaced_by", "alt_id"):
            term[tag].append(value)

    current = {
        t["id"]
        for t in terms
        if t["id"] and not t["obsolete"] and matches(pattern, t["id"])
    }
    retired: dict[str, str] = {}

    def _retire(old: str, successor: str) -> None:
        if old in current or old in retired or not matches(pattern, old):
            return
        retired[old] = successor

    for t in terms:
        ident = t["id"]
        if not ident:
            continue
        if t["obsolete"]:
            successor = t["replaced_by"][0] if t["replaced_by"] else ""
            _retire(ident, successor)
            if successor:
                for alt in t["alt_id"]:
                    _retire(alt, successor)
        elif ident in current:
            for alt in t["alt_id"]:
                _retire(alt, ident)
    return version, sorted(current), dict(sorted(retired.items()))


def _split_pipe(field: str) -> list[str]:
    """Split an HGNC multi-value field on ``|``, trimming quotes and spaces."""
    field = field.strip().strip('"')
    if not field:
        return []
    return [tok.strip().strip('"') for tok in field.split("|") if tok.strip()]


def parse_hgnc_tsv(
    text: str, pattern: str
) -> tuple[str | None, list[str], dict[str, str]]:
    """Extract (version, approved ids, retired map) from an HGNC complete-set TSV.

    Columns are looked up by name, never by position. The approved set is every
    ``symbol`` whose ``status`` is ``Approved`` and matches the source pattern.
    The retired map sends a previous or alias symbol to its approved successor:
    a previous symbol wins over an alias, a symbol that is itself approved is
    never retired, and an ambiguous mapping (two or more approved successors) is
    dropped. Ids and retired keys are sorted by Unicode code point so R and
    Python write byte-identical snapshots. The version is always ``None`` here
    (an HGNC snapshot is dated by its download, not by its content).
    """
    lines = text.splitlines()
    if not lines:
        return None, [], {}
    header = lines[0].split("\t")
    index = {name: i for i, name in enumerate(header)}
    if "symbol" not in index or "status" not in index:
        raise ValueError("HGNC TSV is missing the 'symbol' or 'status' column.")
    c_symbol, c_status = index["symbol"], index["status"]
    c_prev, c_alias = index.get("prev_symbol"), index.get("alias_symbol")

    approved: set[str] = set()
    prev_map: dict[str, set[str]] = {}
    alias_map: dict[str, set[str]] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) <= max(c_symbol, c_status):
            continue
        if fields[c_status].strip() != "Approved":
            continue
        symbol = fields[c_symbol].strip()
        if not symbol or not matches(pattern, symbol):
            continue
        approved.add(symbol)
        if c_prev is not None and c_prev < len(fields):
            for old in _split_pipe(fields[c_prev]):
                prev_map.setdefault(old, set()).add(symbol)
        if c_alias is not None and c_alias < len(fields):
            for old in _split_pipe(fields[c_alias]):
                alias_map.setdefault(old, set()).add(symbol)

    retired: dict[str, str] = {}
    for old in sorted(set(prev_map) | set(alias_map)):
        if not old or old in approved or not matches(pattern, old):
            continue
        targets = prev_map.get(old) or alias_map.get(old)
        if targets and len(targets) == 1:
            retired[old] = next(iter(targets))
    return None, sorted(approved), retired


@dataclass(frozen=True)
class _Builder:
    url: Callable[[Source, str | None], str]
    build: Callable[[str, Source], tuple[str | None, list[str], dict[str, str]]]


def _obo_url(source: Source, version: str | None) -> str:
    return source.cache["obo_url"]


def _obo_build(
    text: str, source: Source
) -> tuple[str | None, list[str], dict[str, str]]:
    return parse_obo(text, source.pattern)


def _hgnc_url(source: Source, version: str | None) -> str:
    template = source.cache["tsv_url"]
    resolved = version if version is not None else source.default_version
    return template.format(version=resolved) if "{version}" in template else template


def _hgnc_build(
    text: str, source: Source
) -> tuple[str | None, list[str], dict[str, str]]:
    return parse_hgnc_tsv(text, source.pattern)


_BUILDERS: dict[str, _Builder] = {
    "obo": _Builder(_obo_url, _obo_build),
    "hgnc_tsv": _Builder(_hgnc_url, _hgnc_build),
}


def _download_text(url: str, timeout: int) -> str:
    """The download seam for ``pull()``: fetch ``url`` and decode it as UTF-8."""
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return response.read().decode("utf-8", errors="replace")


def pull(
    source_db: str, version: str | None = None, quiet: bool = False, timeout: int = 120
) -> Path:
    """Download a full snapshot for cache mode into the cache directory.

    Dispatches on the source's ``cache.builder``: ``obo`` fetches the ontology
    release, ``hgnc_tsv`` fetches the HGNC complete set. Identifiers that match
    the source pattern are written to ``cache_dir()/<source>/<version>.txt``, and
    a retired-id map, when the builder produces one, to the matching
    ``<version>.retired.tsv`` sidecar. An OBO version defaults to the ontology's
    own data-version; an HGNC version defaults to the source's ``default_version``.

    A failed download raises ``urllib.error.URLError``. So does a download that
    holds no identifiers (an HTML error page, an empty file), and then nothing is
    written, so an empty snapshot never becomes the default version.
    """
    source = get_source(source_db)
    if version is not None:
        _validate_version(str(version))
    cache = source.cache
    builder = _BUILDERS.get(cache.get("builder")) if cache else None
    if builder is None:
        raise NoBuilderError(f"No snapshot builder is available for {source_db!r}.")
    url = builder.url(source, version)
    if not quiet:
        print(f"Downloading {url} ...")
    text = _download_text(url, timeout)
    parsed_version, ids, retired = builder.build(text, source)
    if not ids:
        raise urllib.error.URLError(
            f"the download from {url} held no identifiers for {source_db!r}, "
            "so no snapshot was written"
        )
    version = (
        str(version)
        if version is not None
        else (parsed_version or source.default_version)
    )
    if not version:
        raise MissingVersionError(
            f"Could not determine a version for {source_db!r}; pass version."
        )
    dest = cache_dir() / source_db / f"{version}.txt"
    _atomic_write_text(dest, "\n".join(ids) + "\n")
    if retired:
        lines = [f"{old}\t{succ}" for old, succ in sorted(retired.items())]
        _atomic_write_text(
            cache_dir() / source_db / f"{version}.retired.tsv", "\n".join(lines) + "\n"
        )
    if not quiet:
        print(f"Wrote {len(ids)} ids to {dest}")
    return dest
