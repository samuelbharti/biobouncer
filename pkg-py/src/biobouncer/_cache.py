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
from ._pattern import (
    ALIAS,
    FORMAT,
    MALFORMED,
    NEAREST,
    NOT_CURRENT,
    NOT_FOUND,
    REPLACED,
    Verdict,
    _suggest,
    base_id,
    canonical_form,
    malformed_reason,
    matches,
    trim,
)
from ._registry import Source, get_source
from ._version import _USER_AGENT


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


def _parse_retired(text: str) -> tuple[dict[str, str], frozenset[str]]:
    """Parse ``retired<TAB>successor[<TAB>kind]`` lines.

    Returns the map from retired id to successor, where a line with no successor
    maps to ``""``, and the set of retired ids whose third field is ``alias``. A
    line with no third field, or any other value there, is a replaced id.
    """
    mapping: dict[str, str] = {}
    aliases: set[str] = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = line.split("\t")
        mapping[fields[0]] = fields[1] if len(fields) > 1 else ""
        if len(fields) > 2 and fields[2].strip() == ALIAS:
            aliases.add(fields[0])
    return mapping, frozenset(aliases)


def _snapshot_retired(source_db: str, version: str) -> dict[str, str]:
    """Map retired id to successor from the ``<version>.retired.tsv`` sidecar.

    Each non-blank line is a retired id and its successor separated by a tab,
    with an optional third field naming the kind. A line with no successor maps
    to an empty string. No sidecar yields an empty map.
    """
    text = _retired_text(source_db, version)
    if text is None:
        return {}
    return _parse_retired(text)[0]


class Snapshot:
    """One parsed snapshot: the id set, the retired map, and lookup indexes.

    ``aliases`` holds the retired ids whose sidecar line names them an alias; every
    other retired id was replaced. The fuzzy length index and the case-folded
    retired index are built on first use. Instances are shared between calls
    through the snapshot memo, so every field is read-only.
    """

    def __init__(
        self,
        ids: frozenset[str],
        retired: dict[str, str],
        aliases: frozenset[str] = frozenset(),
    ) -> None:
        self.ids = ids
        self.retired = retired
        self.aliases = aliases
        self._fuzzy: dict[int, list[str]] | None = None
        self._retired_folded: dict[str, frozenset[str]] | None = None

    def retired_kind(self, old: str) -> str:
        """The suggestion kind for a retired id: ``"alias"`` or ``"replaced"``."""
        return ALIAS if old in self.aliases else REPLACED

    def fuzzy_index(self) -> dict[int, list[str]]:
        """The ids bucketed by length, for fuzzy suggestions."""
        if self._fuzzy is None:
            self._fuzzy = fuzzy_index(self.ids)
        return self._fuzzy

    def retired_folded(self) -> dict[str, frozenset[str]]:
        """Each lowercase retired key mapped to the retired spellings it covers."""
        if self._retired_folded is None:
            folded: dict[str, set[str]] = {}
            for old in self.retired:
                folded.setdefault(old.lower(), set()).add(old)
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
    if retired_res is None:
        return Snapshot(ids, {})
    retired, aliases = _parse_retired(_read_snapshot(retired_res))
    return Snapshot(ids, retired, aliases)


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


_SAMPLE = "sample"


def default_cache_version(source_db: str, source: Source) -> str | None:
    """The snapshot version cache and existence modes use when none is given.

    Prefers the source's pinned ``default_version`` when a snapshot for it is
    installed, then the newest installed version that is not ``sample``. The
    bundled ``sample`` is never picked here; a caller names it with
    ``version="sample"``. Returns ``None`` when no other snapshot is installed.
    Newest is by natural order (``_natural_compare``), so ``3.10.0`` is newer
    than ``3.9.0`` and a later ISO-8601 date is newer.
    """
    installed = [v for v in _snapshot_versions(source_db) if v != _SAMPLE]
    if not installed:
        return None
    if source.default_version and source.default_version in installed:
        return source.default_version
    return max(installed, key=_natural_key)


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


def no_default_snapshot_error(source_db: str, source: Source) -> Exception:
    """The error when cache mode has no version and no snapshot to default to.

    A source with no snapshot builder and nothing installed gets
    ``MissingVersionError`` saying cache mode is not available. Any other source
    gets ``MissingSnapshotError``: it names ``pull()``, and when the bundled
    sample is installed it names ``version='sample'`` too, since the sample is
    never used without asking.
    """
    if not _has_builder(source) and not _snapshot_versions(source_db):
        return MissingVersionError(_no_cache_message(source_db, source))
    message = (
        f"No snapshot of '{source_db}' is installed. Run pull('{source_db}') to "
        "download one"
    )
    if _SAMPLE in _snapshot_versions(source_db):
        message += ", or pass version='sample' to use the small bundled sample."
    else:
        message += "."
    return MissingSnapshotError(message)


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


def _fuzzy_fallback(source: Source, s: str, snapshot: Snapshot, reason: str) -> Verdict:
    """The edit-distance suggestion, when the source configures ``suggest.fuzzy``.

    A suggestion that equals the input ignoring case is a case fix, so its kind
    is ``"format"``; any other is ``"nearest"``. ``reason`` is the input's shape
    reason for a malformed input and ``"not_found"`` for a well-formed one. A
    case fix of a well-formed input makes it ``"malformed"``, which outranks
    ``"not_found"``.
    """
    suggest = source.suggest or {}
    cfg = suggest.get("fuzzy")
    if not cfg:
        return False, None, None, None, reason
    guess = fuzzy_suggest(
        s,
        snapshot.fuzzy_index(),
        int(cfg["max_distance"]),
        bool(suggest.get("case_insensitive")),
    )
    if guess is None:
        return False, None, None, None, reason
    if guess.lower() == s.lower():
        return False, None, guess, FORMAT, MALFORMED if reason == NOT_FOUND else reason
    return False, None, guess, NEAREST, reason


def _retired_verdict(snapshot: Snapshot, old: str, reason: str) -> Verdict:
    """The verdict for a retired id: its successor and kind, or no suggestion."""
    successor = snapshot.retired[old]
    if not successor:
        return False, None, None, None, reason
    return False, None, successor, snapshot.retired_kind(old), reason


def cache_check(source: Source, s: str, snapshot: Snapshot) -> Verdict:
    """Return ``(valid, normalized, suggestion, suggestion_kind, reason)``.

    ``s`` is not missing. An input with leading or trailing whitespace is
    invalid; the trimmed value is checked, and its normalized form (when valid)
    or its suggestion becomes the suggestion. A well-formed id whose base id is
    in the snapshot is valid. Any other input is invalid, and its suggestion is
    the first of these rules that applies:

    1. The input (its base id when well-formed) is in the retired map: its
       successor, kind ``"replaced"`` or ``"alias"``, or no suggestion when the
       map gives no successor.
    2. The input is malformed and has a format repair (the case, padding, or
       CURIE fix pattern mode gives). A repair in the snapshot is the suggestion,
       kind ``"format"``; a repair in the retired map gives its successor and
       that entry's kind (or no suggestion).
    3. The source sets ``suggest.case_insensitive``: the retired keys equal to
       the input ignoring case, when they all point to one successor. The kind
       is ``"alias"`` when every such key is an alias, else ``"replaced"``.
    4. Fuzzy matching, when the source configures ``suggest.fuzzy``.

    An id that differs from an approved one only by case stays invalid and merely
    suggests the approved spelling. It is not the id in the snapshot, so calling
    it valid would accept input the source does not define, and would stop an
    adapter flagging the cell.

    The reason of an input with whitespace, or one that fails the pattern, is
    ``"wrong_prefix"`` or ``"malformed"`` whatever the suggestion. A well-formed
    input is ``"not_current"`` when rule 1 or 3 matches, ``"malformed"`` when
    its only suggestion is a case fix (rule 4, kind ``"format"``), and
    ``"not_found"`` otherwise, with or without a ``"nearest"`` guess.
    """
    trimmed = trim(s)
    if not trimmed:
        # A blank value has nothing to repair. Fuzzy matching would otherwise
        # offer any symbol within the edit distance of the empty string.
        return False, None, None, None, malformed_reason(source, s)
    if trimmed != s:
        valid, normalized, suggestion, kind, _ = cache_check(source, trimmed, snapshot)
        reason = malformed_reason(source, s)
        if valid:
            return False, None, normalized, FORMAT, reason
        return False, None, suggestion, kind, reason
    canonical = canonical_form(source, s)
    retired = snapshot.retired
    if canonical is not None:
        key = base_id(source, canonical)
        if key in snapshot.ids:
            return True, canonical, None, None, None
        repair = None
        reason = None
    else:
        key = s
        repair = _suggest(source, s)
        reason = malformed_reason(source, s)
    if key in retired:
        return _retired_verdict(snapshot, key, reason or NOT_CURRENT)
    if repair is not None:
        repair_key = base_id(source, repair)
        if repair_key in snapshot.ids:
            return False, None, repair, FORMAT, reason
        if repair_key in retired:
            return _retired_verdict(snapshot, repair_key, reason)
    if (source.suggest or {}).get("case_insensitive"):
        spellings = snapshot.retired_folded().get(key.lower())
        if spellings is not None:
            successors = {retired[old] for old in spellings}
            if len(successors) == 1:
                (successor,) = successors
                if successor:
                    kind = (
                        ALIAS
                        if all(old in snapshot.aliases for old in spellings)
                        else REPLACED
                    )
                    return False, None, successor, kind, reason or NOT_CURRENT
    return _fuzzy_fallback(source, key, snapshot, reason or NOT_FOUND)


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
) -> tuple[str | None, list[str], dict[str, str], list[str]]:
    """Extract (version, approved ids, retired map, aliases) from an HGNC TSV.

    Columns are looked up by name, never by position. The approved set is every
    ``symbol`` whose ``status`` is ``Approved`` and matches the source pattern.
    The retired map sends a previous or alias symbol to its approved successor:
    a previous symbol wins over an alias, a symbol that is itself approved is
    never retired, and an ambiguous mapping (two or more approved successors) is
    dropped. ``aliases`` lists the retired keys that came from ``alias_symbol``
    (and are not a previous symbol), so their suggestions get kind ``"alias"``.
    Ids, retired keys, and aliases are sorted by Unicode code point so R and
    Python write byte-identical snapshots. The version is always ``None`` here
    (an HGNC snapshot is dated by its download, not by its content).
    """
    lines = text.splitlines()
    if not lines:
        return None, [], {}, []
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
    aliases: list[str] = []
    for old in sorted(set(prev_map) | set(alias_map)):
        if not old or old in approved or not matches(pattern, old):
            continue
        targets = prev_map.get(old) or alias_map.get(old)
        if targets and len(targets) == 1:
            retired[old] = next(iter(targets))
            if old not in prev_map:
                aliases.append(old)
    return None, sorted(approved), retired, aliases


_Built = tuple[str | None, list[str], dict[str, str], list[str]]


@dataclass(frozen=True)
class _Builder:
    """A snapshot builder: the download URL and a parser.

    ``build`` returns ``(version, ids, retired, aliases)``; ``aliases`` lists the
    retired ids written with the ``alias`` kind in the sidecar.
    """

    url: Callable[[Source, str | None], str]
    build: Callable[[str, Source], _Built]


def _obo_url(source: Source, version: str | None) -> str:
    return source.cache["obo_url"]


def _obo_build(text: str, source: Source) -> _Built:
    version, ids, retired = parse_obo(text, source.pattern)
    return version, ids, retired, []


def _hgnc_url(source: Source, version: str | None) -> str:
    template = source.cache["tsv_url"]
    resolved = version if version is not None else source.default_version
    return template.format(version=resolved) if "{version}" in template else template


def _hgnc_build(text: str, source: Source) -> _Built:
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


def retired_lines(retired: dict[str, str], aliases) -> list[str]:
    """The sidecar lines for a retired map, sorted by retired id.

    Each line is ``retired<TAB>successor``; an alias gets a third field,
    ``alias``. A replaced id has no third field.
    """
    alias_set = set(aliases)
    return [
        f"{old}\t{succ}\t{ALIAS}" if old in alias_set else f"{old}\t{succ}"
        for old, succ in sorted(retired.items())
    ]


def pull(
    source_db: str, version: str | None = None, quiet: bool = False, timeout: int = 120
) -> Path:
    """Download a full snapshot for cache mode into the cache directory.

    Dispatches on the source's ``cache.builder``: ``obo`` fetches the ontology
    release, ``hgnc_tsv`` fetches the HGNC complete set. Identifiers that match
    the source pattern are written to ``cache_dir()/<source>/<version>.txt``, and
    a retired-id map, when the builder produces one, to the matching
    ``<version>.retired.tsv`` sidecar, with an ``alias`` third field on each HGNC
    alias symbol. An OBO version defaults to the ontology's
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
    parsed_version, ids, retired, aliases = builder.build(text, source)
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
        lines = retired_lines(retired, aliases)
        _atomic_write_text(
            cache_dir() / source_db / f"{version}.retired.tsv", "\n".join(lines) + "\n"
        )
    if not quiet:
        print(f"Wrote {len(ids)} ids to {dest}")
    return dest
