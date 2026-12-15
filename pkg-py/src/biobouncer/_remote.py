"""Remote mode: live existence checks against a source API.

Remote mode mirrors cache mode, with membership in a pinned snapshot replaced by
live existence via a resolver. A resolver names one API and knows how to build a
lookup URL, read a status and body to decide whether the id exists, and reduce
a response to the minimal body to cache. ``_RESOLVERS`` maps each
``remote.resolver`` name in the source specs to its resolver.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import http.client
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ._cache import _atomic_write_text, cache_dir
from ._pattern import (
    FORMAT,
    MALFORMED,
    NOT_CURRENT,
    NOT_FOUND,
    REPLACED,
    SPECIES_MISMATCH,
    _species_ok,
    _suggest,
    base_id,
    canonical_form,
    malformed_reason,
    species_entry,
    trim,
)
from ._registry import Source
from ._version import _USER_AGENT

_OLS_BASE = "https://www.ebi.ac.uk/ols4/api"
_MUTALYZER_BASE = "https://mutalyzer.nl/api/normalize/"
_RCSB_BASE = "https://data.rcsb.org/rest/v1/core/entry/"
_CHEMBL_BASE = "https://www.ebi.ac.uk/chembl/api/data/chembl_id_lookup/"
_REACTOME_BASE = "https://reactome.org/ContentService/data/query/"
_INTERPRO_BASE = "https://www.ebi.ac.uk/interpro/api/entry/"
_RFAM_BASE = "https://rfam.org/family/"
_UNIPARC_BASE = "https://rest.uniprot.org/uniparc/"
_COMPLEXPORTAL_BASE = "https://www.ebi.ac.uk/intact/complex-ws/complex/"
_WIKIPATHWAYS_BASE = "https://www.wikipathways.org/wikipathways-assets/pathways/"
_PROSITE_BASE = "https://prosite.expasy.org/"
_ESUMMARY_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
_ESEARCH_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
_EBISEARCH_RNACENTRAL_BASE = "https://www.ebi.ac.uk/ebisearch/ws/rest/rnacentral"
_GENENAMES_BASE = "https://rest.genenames.org/fetch/"
# RefSeq accessions split across two NCBI databases by their molecule prefix.
_REFSEQ_PROTEIN_PREFIXES = frozenset({"AP", "NP", "WP", "XP", "YP", "ZP"})
_UNSAFE_IDENT = re.compile(r"[^A-Za-z0-9._-]")


def _safe_ident(ident: str) -> str:
    """Turn an identifier into a safe file name.

    Every character outside ``[A-Za-z0-9._-]`` becomes ``_``. This keeps an id
    with a colon, a slash, or a ``>`` (such as an HGVS variant) usable as a cache
    or fixture file name across platforms. The rule matches ``mode-remote.R``.
    """
    return _UNSAFE_IDENT.sub("_", ident)


class RemoteError(RuntimeError):
    """Raised when a remote check fails to get a definite answer."""


class NoResolverError(ValueError):
    """Raised when a source has no remote resolver."""


def _parse_body(text: str) -> dict | None:
    """Parse a JSON body, tolerating an empty or non-JSON payload.

    A proxy or outage can return HTML instead of JSON. That is not a parse
    error to raise here; the status is what decides the answer, so a body that
    does not parse becomes ``None`` and the caller classifies by status.
    """
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


_TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_ATTEMPTS = 3
_BACKOFF_BASE = 0.5  # seconds, doubling each retry: 0.5, 1.0, ...

# Politeness: the minimum seconds between requests to a host. NCBI allows three
# requests a second without an API key. E-utilities lifts that to ten for a
# request that carries the key; other NCBI services, such as the dbSNP Variation
# API, do not read the key, so they stay at three a second. Other hosts are not
# gated here. The limiter matters only when several ids are checked
# concurrently; a single sequential caller is naturally under the limit.
_rate_meta_lock = threading.Lock()
_rate_host_locks: dict[str, threading.Lock] = {}
_rate_last_call: dict[str, float] = {}
_EUTILS_HOST = "eutils.ncbi.nlm.nih.gov"


def _min_interval_for(host: str, keyed: bool = False) -> float:
    """Seconds between requests to ``host``; ``keyed`` means the URL has ``api_key``."""
    # Match the NCBI domain and its subdomains only, so a host such as
    # "notncbi.nlm.nih.gov" is not throttled as NCBI.
    if host == "ncbi.nlm.nih.gov" or host.endswith(".ncbi.nlm.nih.gov"):
        return 0.1 if keyed and host == _EUTILS_HOST else 1.0 / 3.0
    return 0.0


def _carries_api_key(url: str) -> bool:
    """Whether the query string of ``url`` has a non-empty ``api_key``."""
    query = urllib.parse.urlsplit(url).query
    return any(
        key == "api_key" and value
        for key, value in urllib.parse.parse_qsl(query, keep_blank_values=True)
    )


def _host_lock(host: str) -> threading.Lock:
    with _rate_meta_lock:
        lock = _rate_host_locks.get(host)
        if lock is None:
            lock = threading.Lock()
            _rate_host_locks[host] = lock
        return lock


def _rate_limit(url: str) -> None:
    """Space out requests to a rate-limited host, per host, across threads."""
    host = urllib.parse.urlsplit(url).hostname or ""
    interval = _min_interval_for(host, _carries_api_key(url))
    if interval <= 0:
        return
    with _host_lock(host):
        wait = interval - (time.monotonic() - _rate_last_call.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        _rate_last_call[host] = time.monotonic()


def _http_get_once(url: str, timeout: int = 30) -> tuple[int, dict | None]:
    """One GET request: return ``(status, parsed_json_or_None)``.

    HTTP error statuses such as 404 flow through as a status. A network or
    timeout failure raises ``RemoteError``.
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT, "Accept": "application/json"}
    )
    return _read_response(request, url, timeout)


def _http_post_once(url: str, data: str, timeout: int = 30) -> tuple[int, dict | None]:
    """One POST request with a JSON body: return ``(status, parsed_json)``.

    Used by GraphQL resolvers (Open Targets), where the query travels in the body,
    not the URL. Failure handling matches ``_http_get_once``.
    """
    request = urllib.request.Request(
        url,
        data=data.encode("utf-8"),
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    return _read_response(request, url, timeout)


# Query parameters that carry a credential, never persisted or logged.
_REDACTED_PARAMS = ("api_key", "email")


def _redact_url(url: str) -> str:
    """Mask secret query parameters (the NCBI key, contact email) in a URL.

    The request URL is stored in the remote cache and shown in error messages, so
    any credential in its query string is masked so it never leaks to disk or a
    bug report. A URL with no secret parameter is returned unchanged, so offline
    fixtures and cached files stay byte-identical.
    """
    split = urllib.parse.urlsplit(url)
    if not split.query:
        return url
    pairs = urllib.parse.parse_qsl(split.query, keep_blank_values=True)
    if not any(key in _REDACTED_PARAMS for key, _ in pairs):
        return url
    redacted = [
        (key, "REDACTED" if key in _REDACTED_PARAMS else value) for key, value in pairs
    ]
    return urllib.parse.urlunsplit(
        split._replace(query=urllib.parse.urlencode(redacted))
    )


def _read_response(
    request: urllib.request.Request, url: str, timeout: int
) -> tuple[int, dict | None]:
    """Send ``request`` and return ``(status, parsed_body)``.

    An HTTP error status flows through as a status. A transport failure raises
    ``RemoteError``: a network or timeout error (``URLError``, ``TimeoutError``,
    ``ConnectionError`` and any other ``OSError``) and a broken HTTP exchange
    (``http.client.HTTPException``, such as ``IncompleteRead`` for a truncated
    body or ``BadStatusLine`` for a reply that is not HTTP). ``_retry_request``
    retries it, so ``on_error="indeterminate"`` sees it as one indeterminate id.
    """
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, _parse_body(
                response.read().decode("utf-8", errors="replace")
            )
    except urllib.error.HTTPError as error:
        try:
            text = error.read().decode("utf-8", errors="replace")
        except (http.client.HTTPException, OSError):
            text = ""  # The status decides; an unreadable error body is dropped.
        return error.code, _parse_body(text)
    except (http.client.HTTPException, OSError) as error:
        detail = str(error).strip()
        name = type(error).__name__
        if isinstance(error, http.client.HTTPException) and not detail.startswith(name):
            detail = f"{name}: {detail}"
        raise RemoteError(
            f"Remote request failed for {_redact_url(url)!r}: {detail}"
        ) from error


def _retry_request(fetch: Callable[[], tuple[int, dict | None]]):
    """Call ``fetch`` with a bounded retry on transient failures.

    A network error, a 429, or a 5xx is usually transient, so it is retried a few
    times with exponential backoff. A non-transient status (200, 404, and so on)
    returns at once for the resolver to classify. A network error that persists
    past the last attempt raises ``RemoteError``; a transient status that persists
    is returned so the resolver raises its own clear error.
    """
    last_error: RemoteError | None = None
    status: int | None = None
    body: dict | None = None
    for attempt in range(_MAX_ATTEMPTS):
        try:
            status, body = fetch()
        except RemoteError as error:
            last_error = error
        else:
            if status not in _TRANSIENT_STATUSES:
                return status, body
            last_error = None
        if attempt + 1 < _MAX_ATTEMPTS:
            time.sleep(_BACKOFF_BASE * (2**attempt))
    if last_error is not None:
        raise last_error
    return status, body


def _http_get(url: str, timeout: int = 30) -> tuple[int, dict | None]:
    """The GET network seam, with per-host politeness and bounded retry."""
    _rate_limit(url)
    return _retry_request(lambda: _http_get_once(url, timeout))


def _http_post(url: str, data: str, timeout: int = 30) -> tuple[int, dict | None]:
    """The POST network seam for GraphQL resolvers, matching ``_http_get``."""
    _rate_limit(url)
    return _retry_request(lambda: _http_post_once(url, data, timeout))


_STAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_stamp() -> str:
    """The current UTC time as a second-precision ISO-8601 stamp."""
    return _utc_now().strftime(_STAMP_FORMAT)


_ttl_warned = False


def _warn_bad_ttl(raw: str) -> None:
    """Warn once per process that ``BIOBOUNCER_REMOTE_TTL`` was not usable."""
    global _ttl_warned
    if _ttl_warned:
        return
    _ttl_warned = True
    warnings.warn(
        f"BIOBOUNCER_REMOTE_TTL={raw!r} is not a non-negative number of seconds, "
        "so it is ignored and cached remote responses do not expire.",
        UserWarning,
        stacklevel=2,
    )


def _remote_ttl() -> float | None:
    """Cache time-to-live in seconds from ``BIOBOUNCER_REMOTE_TTL``, or None.

    Unset, empty, or zero means no expiry: a cached response is served
    regardless of age. A positive value makes a cached response older than that
    many seconds stale, so it is refetched. Any other value (``1h``, ``-5``,
    ``nan``) also means no expiry, and the first one seen in a process gives a
    ``UserWarning`` that names it.
    """
    raw = os.environ.get("BIOBOUNCER_REMOTE_TTL")
    if not raw:
        return None
    try:
        ttl = float(raw)
    except ValueError:
        ttl = math.nan
    if math.isnan(ttl) or ttl < 0:
        _warn_bad_ttl(raw)
        return None
    return ttl if ttl > 0 else None


def _is_stale(fetched_at: str | None, ttl: float | None) -> bool:
    """Whether a response fetched at ``fetched_at`` has aged past ``ttl`` seconds."""
    if ttl is None:
        return False
    if not fetched_at:
        return True  # No timestamp to trust, so treat it as stale.
    try:
        stamped = datetime.strptime(fetched_at, _STAMP_FORMAT).replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return True
    return (_utc_now() - stamped).total_seconds() > ttl


_DIGITS = re.compile("[0-9]+")


def _unreadable(api: str, field: str) -> RemoteError:
    """The error for a 200 response that does not carry the field the check reads.

    An outage or proxy page, an empty body, or a reply in another shape answers
    200 without the answer. Reading it as absent would cache a wrong answer, so
    it is indeterminate: raised, never cached, and ``valid=None`` under
    ``on_error="indeterminate"``.
    """
    return RemoteError(f"{api} returned a 200 response with no readable {field}.")


def _field(body: object, *path: str) -> object:
    """Follow ``path`` through nested JSON objects; None when any step is missing."""
    for key in path:
        if not isinstance(body, dict):
            return None
        body = body.get(key)
    return body


def _count(value: object, allow_string: bool) -> float | None:
    """A count from a JSON field, or None when it is not one.

    A count is a finite JSON number (not a boolean). With ``allow_string``, a
    string of ASCII digits (``"12"``) is a count too, as E-utilities and Solr
    send them.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if allow_string and isinstance(value, str) and _DIGITS.fullmatch(value):
        return float(value)
    return None


def _ols_count(body: dict | None) -> float:
    """The matching-term count (``page.totalElements``) of an OLS response."""
    count = _count(_field(body, "page", "totalElements"), allow_string=False)
    if count is None:
        raise _unreadable("OLS", "page.totalElements")
    return count


def _ols_term(body: dict | None) -> dict:
    """The first term of an OLS response, or an empty dict when there is none."""
    terms = _field(body, "_embedded", "terms")
    term = terms[0] if isinstance(terms, list) and terms else None
    return term if isinstance(term, dict) else {}


def _uniprot_active(body: dict | None) -> bool:
    """Whether a UniProt entry is an active (non-deleted) UniProtKB record."""
    entry_type = _field(body, "entryType")
    if not isinstance(entry_type, str):
        raise _unreadable("UniProt", "entryType")
    return entry_type.startswith("UniProtKB")


def _uniprot_inactive(status: int, body: dict | None) -> bool:
    """Whether UniProt answered with an inactive (deleted) entry.

    Called only for an id ``exists`` reported absent. A 200 answer is then an
    entry UniProt knows that is no longer active; a 404 is an unknown accession.
    """
    return status == 200


def _normalize_obo(s: str | None) -> str | None:
    """Normalize a successor reference to a colon obo_id.

    Accepts a short form such as ``"GO_0006915"`` or a full IRI such as
    ``"http://purl.obolibrary.org/obo/MONDO_0005016"``. Takes the substring after
    the last slash, then turns the first underscore into a colon. A missing or
    empty value returns None.
    """
    if not s:
        return None
    tail = s.rsplit("/", 1)[-1]
    return tail.replace("_", ":", 1)


def _uniprot_species_ok(source: Source, body: dict | None, species) -> bool:
    """Whether a UniProt entry's organism matches the requested ``species``.

    ``species`` is a canonical name from the source's species map, already
    checked by ``resolve_species``. No species, a source without the organism
    scheme, or a body with no organism taxon id all pass. Otherwise the entry's
    organism taxon id has to equal the taxon of the requested species.
    """
    entry = species_entry(source, species)
    if entry is None:
        return True
    if source.species.get("scheme") != "uniprot_organism":
        return True
    expected = entry.get("taxon")
    if expected is None:
        return True
    body_taxon = ((body or {}).get("organism") or {}).get("taxonId")
    if body_taxon is None:
        return True
    try:
        return int(body_taxon) == int(expected)
    except (TypeError, ValueError):
        # A malformed organism taxon cannot be compared; stay lenient and do not
        # fail (or crash) the id on it.
        return True


@dataclass(frozen=True)
class Resolver:
    """One remote API: how to address it and how to read its answers.

    ``subkey`` names the cache and fixture subdirectory for a source (the
    ontology for OLS, a fixed endpoint name otherwise). ``url`` builds the
    lookup URL. ``exists`` reads ``(status, body)`` to say whether the id
    exists, and raises ``RemoteError`` for an indeterminate status, or for a 200
    response whose body lacks the field the check reads. ``cache_body`` reduces
    a response to the minimal body to persist, and keeps every field ``exists``
    and ``retired`` read, so a cached entry gives the same answer. ``species_ok``
    decides, for an id that exists, whether it belongs to the requested species;
    it reads the id prefix, the response body, or neither depending on the
    source. ``retired(source, ident, body)`` decides, for an id that exists,
    whether it is not current and returns ``(is_retired, successor)``. It gets
    the requested id, so a resolver can compare it with the record it got back
    (an approved symbol of another case, a primary accession).
    ``successor_kind(ident, successor)`` names the suggestion kind of a
    successor; it is ``"replaced"`` unless the resolver says otherwise.
    ``inactive(status, body)`` decides, for an id ``exists`` reported absent,
    whether the source still knows it as an inactive record (reason
    ``"not_current"``) and not as an unknown id (reason ``"not_found"``); it is
    false unless the resolver says otherwise.
    """

    name: str
    subkey: Callable[[Source], str]
    url: Callable[[Source, str], str]
    exists: Callable[[int, dict | None], bool]
    cache_body: Callable[[int, dict | None], dict | None]
    species_ok: Callable[[Source, str, dict | None, object], bool]
    retired: Callable[[Source, str, dict | None], tuple[bool, str | None]]
    # A GraphQL/POST resolver sets ``body`` to build the request body for an id;
    # when it is None (the default) the request is a GET with the query in the URL.
    body: Callable[[Source, str], str] | None = None
    successor_kind: Callable[[str, str], str] = lambda ident, successor: REPLACED
    inactive: Callable[[int, dict | None], bool] = lambda status, body: False


def _ols_subkey(source: Source) -> str:
    return source.remote["ols_ontology"]


def _ols_obo_id(source: Source, ident: str) -> str:
    """The obo_id to query OLS with.

    Most ontology sources use the id as-is. A source may set ``obo_prefix`` to
    rewrite the id's prefix for OLS, for example ``ORPHA:558`` becomes
    ``Orphanet:558`` for the ordo ontology.
    """
    prefix = source.remote.get("obo_prefix")
    if prefix:
        return f"{prefix}:{ident.split(':', 1)[-1]}"
    return ident


def _ols_url(source: Source, ident: str) -> str:
    obo = _ols_obo_id(source, ident)
    return f"{_OLS_BASE}/ontologies/{source.remote['ols_ontology']}/terms?obo_id={obo}"


def _ols_exists(status: int, body: dict | None) -> bool:
    if status == 200:
        return _ols_count(body) >= 1
    if status == 404:
        return False
    raise RemoteError(f"OLS returned unexpected status {status}.")


def _ols_cache_body(status: int, body: dict | None) -> dict | None:
    if status == 200:
        term = _ols_term(body)
        return {
            "page": {"totalElements": _field(body, "page", "totalElements")},
            "_embedded": {
                "terms": [
                    {
                        "is_obsolete": bool(term.get("is_obsolete")),
                        "term_replaced_by": term.get("term_replaced_by"),
                    }
                ]
            },
        }
    return None


def _ols_species_ok(source: Source, ident: str, body: dict | None, species) -> bool:
    # OLS terms are not species scoped; existence is the whole answer.
    return True


def _ols_retired(
    source: Source, ident: str, body: dict | None
) -> tuple[bool, str | None]:
    term = _ols_term(body)
    if term.get("is_obsolete"):
        return True, _normalize_obo(term.get("term_replaced_by"))
    return False, None


def _ensembl_subkey(source: Source) -> str:
    return "id"


def _ensembl_url(source: Source, ident: str) -> str:
    return f"https://rest.ensembl.org/lookup/id/{ident}?content-type=application/json"


def _ensembl_exists(status: int, body: dict | None) -> bool:
    # Ensembl answers 400 for a well-formed but unknown id; a 404 is treated as
    # absent too.
    if status == 200:
        return True
    if status in (400, 404):
        return False
    raise RemoteError(f"Ensembl returned unexpected status {status}.")


def _ensembl_cache_body(status: int, body: dict | None) -> dict | None:
    return None


def _ensembl_species_ok(source: Source, ident: str, body: dict | None, species) -> bool:
    # Ensembl encodes species in the id prefix, so the offline check suffices.
    return _species_ok(source, ident, species)


def _ensembl_retired(
    source: Source, ident: str, body: dict | None
) -> tuple[bool, str | None]:
    # Ensembl existence has no obsolete-with-successor concept here.
    return False, None


def _uniprot_subkey(source: Source) -> str:
    return "uniprotkb"


def _uniprot_url(source: Source, ident: str) -> str:
    return f"https://rest.uniprot.org/uniprotkb/{ident}.json"


def _uniprot_exists(status: int, body: dict | None) -> bool:
    if status == 200:
        return _uniprot_active(body)
    if status == 404:
        return False
    raise RemoteError(f"UniProt returned unexpected status {status}.")


def _uniprot_cache_body(status: int, body: dict | None) -> dict | None:
    # Keep the primary accession (a secondary accession answers with its primary
    # entry), the entry type, and the organism taxon.
    if status == 200:
        return {
            "primaryAccession": _field(body, "primaryAccession"),
            "entryType": _field(body, "entryType"),
            "organism": {"taxonId": _field(body, "organism", "taxonId")},
        }
    return None


def _uniprot_species_ok_id(
    source: Source, ident: str, body: dict | None, species
) -> bool:
    # A UniProt accession does not encode species, so read it from the body.
    return _uniprot_species_ok(source, body, species)


def _uniprot_retired(
    source: Source, ident: str, body: dict | None
) -> tuple[bool, str | None]:
    # A secondary accession resolves to its primary entry. It is not the current
    # accession, so it is invalid and the primary accession is suggested. A body
    # with no primaryAccession is read as current. A deleted entry is handled by
    # exists (an inactive entryType), not here.
    primary = _field(body, "primaryAccession")
    if isinstance(primary, str) and primary and primary != ident:
        return True, primary
    return False, None


def _mutalyzer_subkey(source: Source) -> str:
    return "normalize"


def _mutalyzer_url(source: Source, ident: str) -> str:
    return _MUTALYZER_BASE + urllib.parse.quote(ident, safe="")


# The Mutalyzer error code for a reference sequence it could not retrieve.
_MUTALYZER_RETRIEVAL = "ERETR"


def _mutalyzer_error_codes(body: dict | None) -> list[str]:
    """The ``code`` of each error in a 422 body (``custom.errors``)."""
    errors = _field(body, "custom", "errors")
    if not isinstance(errors, list):
        return []
    return [e["code"] for e in errors if isinstance(e, dict) and "code" in e]


def _mutalyzer_exists(status: int, body: dict | None) -> bool:
    # Mutalyzer normalizes a valid variant (200) and rejects one that is not
    # consistent with its reference (422): a wrong reference base or residue, or
    # a coordinate out of range. A 422 whose errors include ERETR means the
    # reference could not be retrieved, which says nothing about the variant, so
    # it is indeterminate.
    if status == 200:
        return True
    if status == 422:
        if _MUTALYZER_RETRIEVAL in _mutalyzer_error_codes(body):
            raise RemoteError(
                "Mutalyzer could not retrieve the reference sequence (ERETR)."
            )
        return False
    raise RemoteError(f"Mutalyzer returned unexpected status {status}.")


def _mutalyzer_cache_body(status: int, body: dict | None) -> dict | None:
    # The status alone gives the answer, so no body is persisted.
    return None


def _mutalyzer_species_ok(
    source: Source, ident: str, body: dict | None, species
) -> bool:
    # An HGVS variant is named against a specific reference, not a species map.
    return True


def _mutalyzer_retired(
    source: Source, ident: str, body: dict | None
) -> tuple[bool, str | None]:
    return False, None


def _dbsnp_subkey(source: Source) -> str:
    return "refsnp"


def _dbsnp_url(source: Source, ident: str) -> str:
    number = ident[2:] if ident[:2].lower() == "rs" else ident
    return f"https://api.ncbi.nlm.nih.gov/variation/v0/refsnp/{number}"


_DBSNP_PRIMARY = "primary_snapshot_data"
_DBSNP_MERGED = "merged_snapshot_data"
_DBSNP_WITHDRAWN = "withdrawn_snapshot_data"


def _dbsnp_has(body: dict | None, block: str) -> bool:
    """Whether a RefSNP body carries ``block`` as a JSON object."""
    return isinstance(_field(body, block), dict)


def _dbsnp_merged_into(body: dict | None) -> str | None:
    """The primary rsID number a merged record points to, or None for a primary."""
    ids = _field(body, _DBSNP_MERGED, "merged_into")
    return str(ids[0]) if isinstance(ids, list) and ids else None


def _dbsnp_exists(status: int, body: dict | None) -> bool:
    # A RefSNP record is one of three kinds, each with its own block. A 200 body
    # with none of them does not answer the question.
    if status == 200:
        if not any(
            _dbsnp_has(body, block)
            for block in (_DBSNP_PRIMARY, _DBSNP_MERGED, _DBSNP_WITHDRAWN)
        ):
            raise _unreadable("dbSNP", "primary, merged, or withdrawn snapshot data")
        return True
    if status == 404:
        return False
    raise RemoteError(f"dbSNP returned unexpected status {status}.")


def _dbsnp_cache_body(status: int, body: dict | None) -> dict | None:
    # Persist a marker of the record kind: the merge pointer for a merged
    # record, else an empty withdrawn, primary, or merged block.
    if status != 200:
        return None
    target = _dbsnp_merged_into(body)
    if target:
        return {_DBSNP_MERGED: {"merged_into": [target]}}
    for block in (_DBSNP_WITHDRAWN, _DBSNP_PRIMARY, _DBSNP_MERGED):
        if _dbsnp_has(body, block):
            return {block: {}}
    return None


def _dbsnp_species_ok(source: Source, ident: str, body: dict | None, species) -> bool:
    return True


def _dbsnp_retired(
    source: Source, ident: str, body: dict | None
) -> tuple[bool, str | None]:
    # A merged rsID still resolves but is not current; suggest the primary id. A
    # withdrawn rsID is not current either, and has no successor.
    target = _dbsnp_merged_into(body)
    if target:
        return True, f"rs{target}"
    if _dbsnp_has(body, _DBSNP_WITHDRAWN):
        return True, None
    return False, None


def _pdb_url(source: Source, ident: str) -> str:
    return _RCSB_BASE + ident


def _chembl_url(source: Source, ident: str) -> str:
    # The id-lookup endpoint resolves a ChEMBL id of any entity type (compound,
    # target, assay, document, and so on), so one call covers the whole source.
    return f"{_CHEMBL_BASE}{ident}.json"


def _reactome_url(source: Source, ident: str) -> str:
    return _REACTOME_BASE + ident


def _interpro_subkey(source: Source) -> str:
    return source.remote["interpro_db"]


def _interpro_url(source: Source, ident: str) -> str:
    # One InterPro API serves several member databases; the source names which
    # (interpro or pfam), and the entry path selects it.
    return f"{_INTERPRO_BASE}{source.remote['interpro_db']}/{ident}"


def _interpro_exists(status: int, body: dict | None) -> bool:
    # The entry endpoint answers 204 (no content) for a well-formed accession
    # that is not a current entry, and 200 when it exists.
    if status == 200:
        return True
    if status in (204, 404):
        return False
    raise RemoteError(f"InterPro returned unexpected status {status}.")


def _interpro_cache_body(status: int, body: dict | None) -> dict | None:
    # The status alone gives the answer, so no body is persisted.
    return None


def _interpro_species_ok(
    source: Source, ident: str, body: dict | None, species
) -> bool:
    # A family or domain accession is not species scoped.
    return True


def _interpro_retired(
    source: Source, ident: str, body: dict | None
) -> tuple[bool, str | None]:
    # Existence only; a deleted accession is reported as absent, not with a
    # successor.
    return False, None


# Shared building blocks for existence-only resolvers whose whole answer is the
# HTTP status: 200 exists, 404 is absent, the body is never consulted, and the id
# is neither species scoped nor tracked for retirement.
def _exists_by_404(status: int, body: dict | None) -> bool:
    if status == 200:
        return True
    if status == 404:
        return False
    raise RemoteError(f"Remote source returned unexpected status {status}.")


def _no_cache_body(status: int, body: dict | None) -> dict | None:
    return None


def _species_agnostic(source: Source, ident: str, body: dict | None, species) -> bool:
    return True


def _never_retired(
    source: Source, ident: str, body: dict | None
) -> tuple[bool, str | None]:
    return False, None


def _rfam_url(source: Source, ident: str) -> str:
    return f"{_RFAM_BASE}{ident}?content-type=application/json"


def _uniparc_url(source: Source, ident: str) -> str:
    return f"{_UNIPARC_BASE}{ident}.json"


def _complexportal_url(source: Source, ident: str) -> str:
    return f"{_COMPLEXPORTAL_BASE}{ident}"


def _wikipathways_url(source: Source, ident: str) -> str:
    # The asset path repeats the id: .../pathways/WP554/WP554.gpml.
    return f"{_WIKIPATHWAYS_BASE}{ident}/{ident}.gpml"


def _prosite_url(source: Source, ident: str) -> str:
    # One ExPASy entry endpoint resolves both PROSITE patterns and profiles.
    return f"{_PROSITE_BASE}{ident}"


def _ncbi_suffix() -> str:
    """Extra E-utilities query params when an NCBI key is configured, else empty.

    NCBI throttles anonymous E-utilities at three requests a second and lifts it
    to ten with a key. When ``NCBI_API_KEY`` is set the key is added, along with
    the ``tool`` and (if ``NCBI_EMAIL`` is set) ``email`` that NCBI asks callers
    to identify themselves with. With no key the URL is unchanged, so the offline
    fixtures stay valid.
    """
    key = os.environ.get("NCBI_API_KEY")
    if not key:
        return ""
    parts = [f"api_key={urllib.parse.quote(key, safe='')}", "tool=biobouncer"]
    email = os.environ.get("NCBI_EMAIL")
    if email:
        parts.append(f"email={urllib.parse.quote(email, safe='')}")
    return "&" + "&".join(parts)


def _refseq_db(ident: str) -> str:
    """Pick the NCBI database for a RefSeq accession from its molecule prefix.

    Protein accessions (NP, XP, YP, WP, AP, ZP) live in the protein database; all
    other RefSeq prefixes are nucleotide records in nuccore.
    """
    prefix = ident.split("_", 1)[0].upper()
    return "protein" if prefix in _REFSEQ_PROTEIN_PREFIXES else "nuccore"


def _refseq_url(source: Source, ident: str) -> str:
    return f"{_ESUMMARY_BASE}?db={_refseq_db(ident)}&id={ident}&retmode=json{_ncbi_suffix()}"


def _esummary_uids(body: dict | None) -> list:
    """The uid list of an E-utilities esummary response (``result.uids``).

    The ``result`` object is required; a missing or non-list ``uids`` inside it
    counts as no uid.
    """
    result = _field(body, "result")
    if not isinstance(result, dict):
        raise _unreadable("NCBI E-utilities", "result")
    uids = result.get("uids")
    return uids if isinstance(uids, list) else []


def _refseq_exists(status: int, body: dict | None) -> bool:
    # esummary answers 200 with an empty uid list and an error field for an
    # unknown accession, so existence is decided from the body, not the status.
    if status != 200:
        raise RemoteError(f"NCBI E-utilities returned unexpected status {status}.")
    return len(_esummary_uids(body)) >= 1


def _refseq_cache_body(status: int, body: dict | None) -> dict | None:
    # Persist only the resolved uid list, which is all existence needs.
    if status == 200:
        return {"result": {"uids": list(_esummary_uids(body))}}
    return None


def _clinvar_url(source: Source, ident: str) -> str:
    # esearch matches a full accession of any type (VCV, RCV, or SCV), so one
    # search covers the whole source.
    return f"{_ESEARCH_BASE}?db=clinvar&term={ident}&retmode=json{_ncbi_suffix()}"


def _esearch_count(body: dict | None) -> float:
    """The hit count of an E-utilities esearch response (``esearchresult.count``).

    NCBI sends it as a string of digits; a number is accepted too.
    """
    count = _count(_field(body, "esearchresult", "count"), allow_string=True)
    if count is None:
        raise _unreadable("NCBI E-utilities", "esearchresult.count")
    return count


def _clinvar_exists(status: int, body: dict | None) -> bool:
    if status != 200:
        raise RemoteError(f"NCBI E-utilities returned unexpected status {status}.")
    return _esearch_count(body) >= 1


def _clinvar_cache_body(status: int, body: dict | None) -> dict | None:
    # Persist only the hit count, as received, which is all existence needs.
    if status == 200:
        return {"esearchresult": {"count": _field(body, "esearchresult", "count")}}
    return None


def _ebisearch_hitcount(body: dict | None) -> float:
    """The hit count (``hitCount``) of an EBI Search response."""
    count = _count(_field(body, "hitCount"), allow_string=True)
    if count is None:
        raise _unreadable("EBI Search", "hitCount")
    return count


def _mirbase_url(source: Source, ident: str) -> str:
    # miRBase has no existence API, so a mature accession is checked against
    # RNAcentral through EBI Search, which indexes miRBase.
    return f"{_EBISEARCH_RNACENTRAL_BASE}?query={ident}&format=json"


def _mirbase_exists(status: int, body: dict | None) -> bool:
    if status != 200:
        raise RemoteError(f"EBI Search returned unexpected status {status}.")
    return _ebisearch_hitcount(body) >= 1


def _mirbase_cache_body(status: int, body: dict | None) -> dict | None:
    # Persist only the hit count, as received, which is all existence needs.
    if status == 200:
        return {"hitCount": _field(body, "hitCount")}
    return None


def _genenames_doc(body: dict | None) -> dict:
    """The first doc of a genenames response, or an empty dict when there is none."""
    docs = _field(body, "response", "docs")
    doc = docs[0] if isinstance(docs, list) and docs else None
    return doc if isinstance(doc, dict) else {}


def _genenames_approved(body: dict | None) -> bool:
    """Whether a genenames fetch resolved to an approved symbol.

    ``response.numFound`` is required (a number or a string of digits). An
    approved doc has to carry its ``symbol``, which the case check reads.
    """
    found = _count(_field(body, "response", "numFound"), allow_string=True)
    if found is None:
        raise _unreadable("genenames.org", "response.numFound")
    if found < 1:
        return False
    doc = _genenames_doc(body)
    if str(doc.get("status")) != "Approved":
        return False
    symbol = doc.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        raise _unreadable("genenames.org", "symbol for the approved record")
    return True


def _genenames_url(source: Source, ident: str) -> str:
    # The HGNC REST service answers JSON only through the Accept header, which the
    # transport sends for every request. A previous or withdrawn symbol is not an
    # approved symbol and so is absent here; cache mode carries the successor map.
    return f"{_GENENAMES_BASE}symbol/{ident}"


def _genenames_exists(status: int, body: dict | None) -> bool:
    # genenames answers 200 with numFound 0 for a symbol it does not know, so
    # existence is decided from the body, not the status.
    if status == 200:
        return _genenames_approved(body)
    if status == 404:
        return False
    raise RemoteError(f"genenames.org returned unexpected status {status}.")


def _genenames_cache_body(status: int, body: dict | None) -> dict | None:
    # Persist only the count and the first doc's status and symbol, which is all
    # existence and the case check need.
    if status == 200:
        doc = _genenames_doc(body)
        kept = [{"status": doc.get("status"), "symbol": doc.get("symbol")}]
        return {
            "response": {
                "numFound": _field(body, "response", "numFound"),
                "docs": kept if doc else [],
            }
        }
    return None


def _genenames_retired(
    source: Source, ident: str, body: dict | None
) -> tuple[bool, str | None]:
    # genenames matches a symbol without case, so brca1 finds BRCA1. The input
    # is not the approved spelling, so it is invalid and the approved symbol is
    # suggested, as cache mode does.
    symbol = _genenames_doc(body).get("symbol")
    if isinstance(symbol, str) and symbol and symbol != ident:
        return True, symbol
    return False, None


def _genenames_successor_kind(ident: str, successor: str) -> str:
    # genenames answers a symbol in another case with the approved spelling, so
    # a successor that differs only by case is a format fix.
    return FORMAT if successor.lower() == ident.lower() else REPLACED


_OPENTARGETS_URL = "https://api.platform.opentargets.org/api/v4/graphql"
# A fixed, minimal query: fetch the target by its Ensembl gene id. A gene the
# platform does not cover comes back as a null ``target``.
_OPENTARGETS_QUERY = (
    "query biobouncer($ensemblId: String!) { target(ensemblId: $ensemblId) { id } }"
)


def _opentargets_url(source: Source, ident: str) -> str:
    return _OPENTARGETS_URL


def _opentargets_body(source: Source, ident: str) -> str:
    return json.dumps({"query": _OPENTARGETS_QUERY, "variables": {"ensemblId": ident}})


def _opentargets_target(body: dict | None) -> object:
    """The ``data.target`` of a GraphQL reply, None for a gene not covered.

    A reply with a non-empty ``errors`` list, or whose ``data`` is not an
    object, does not answer the query.
    """
    errors = _field(body, "errors")
    if isinstance(errors, list) and errors:
        raise RemoteError("Open Targets returned a 200 response with GraphQL errors.")
    data = _field(body, "data")
    if not isinstance(data, dict):
        raise _unreadable("Open Targets", "data")
    return data.get("target")


def _opentargets_exists(status: int, body: dict | None) -> bool:
    # GraphQL answers 200 with a null target for a gene the platform does not
    # cover, so existence is read from the body, not the status.
    if status == 200:
        return _opentargets_target(body) is not None
    raise RemoteError(f"Open Targets returned unexpected status {status}.")


def _opentargets_cache_body(status: int, body: dict | None) -> dict | None:
    # Persist only whether the target resolved, which is all existence needs.
    if status == 200:
        target = _opentargets_target(body)
        keep = None if target is None else {"id": _field(target, "id")}
        return {"data": {"target": keep}}
    return None


_OLS = Resolver(
    name="ols",
    subkey=_ols_subkey,
    url=_ols_url,
    exists=_ols_exists,
    cache_body=_ols_cache_body,
    species_ok=_ols_species_ok,
    retired=_ols_retired,
)
_ENSEMBL = Resolver(
    name="ensembl",
    subkey=_ensembl_subkey,
    url=_ensembl_url,
    exists=_ensembl_exists,
    cache_body=_ensembl_cache_body,
    species_ok=_ensembl_species_ok,
    retired=_ensembl_retired,
)
_UNIPROT = Resolver(
    name="uniprot",
    subkey=_uniprot_subkey,
    url=_uniprot_url,
    exists=_uniprot_exists,
    cache_body=_uniprot_cache_body,
    species_ok=_uniprot_species_ok_id,
    retired=_uniprot_retired,
    inactive=_uniprot_inactive,
)

_MUTALYZER = Resolver(
    name="mutalyzer",
    subkey=_mutalyzer_subkey,
    url=_mutalyzer_url,
    exists=_mutalyzer_exists,
    cache_body=_mutalyzer_cache_body,
    species_ok=_mutalyzer_species_ok,
    retired=_mutalyzer_retired,
)

_DBSNP = Resolver(
    name="dbsnp",
    subkey=_dbsnp_subkey,
    url=_dbsnp_url,
    exists=_dbsnp_exists,
    cache_body=_dbsnp_cache_body,
    species_ok=_dbsnp_species_ok,
    retired=_dbsnp_retired,
)

_PDB = Resolver(
    name="pdb",
    subkey=lambda source: "entry",
    url=_pdb_url,
    exists=_exists_by_404,
    cache_body=_no_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_CHEMBL = Resolver(
    name="chembl",
    subkey=lambda source: "lookup",
    url=_chembl_url,
    exists=_exists_by_404,
    cache_body=_no_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_REACTOME = Resolver(
    name="reactome",
    subkey=lambda source: "query",
    url=_reactome_url,
    exists=_exists_by_404,
    cache_body=_no_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_INTERPRO = Resolver(
    name="interpro",
    subkey=_interpro_subkey,
    url=_interpro_url,
    exists=_interpro_exists,
    cache_body=_interpro_cache_body,
    species_ok=_interpro_species_ok,
    retired=_interpro_retired,
)

_RFAM = Resolver(
    name="rfam",
    subkey=lambda source: "family",
    url=_rfam_url,
    exists=_exists_by_404,
    cache_body=_no_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_UNIPARC = Resolver(
    name="uniparc",
    subkey=lambda source: "uniparc",
    url=_uniparc_url,
    exists=_exists_by_404,
    cache_body=_no_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_COMPLEXPORTAL = Resolver(
    name="complexportal",
    subkey=lambda source: "complex",
    url=_complexportal_url,
    exists=_exists_by_404,
    cache_body=_no_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_WIKIPATHWAYS = Resolver(
    name="wikipathways",
    subkey=lambda source: "pathways",
    url=_wikipathways_url,
    exists=_exists_by_404,
    cache_body=_no_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_PROSITE = Resolver(
    name="prosite",
    subkey=lambda source: "entry",
    url=_prosite_url,
    exists=_exists_by_404,
    cache_body=_no_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_REFSEQ = Resolver(
    name="refseq",
    subkey=lambda source: "esummary",
    url=_refseq_url,
    exists=_refseq_exists,
    cache_body=_refseq_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_CLINVAR = Resolver(
    name="clinvar",
    subkey=lambda source: "esearch",
    url=_clinvar_url,
    exists=_clinvar_exists,
    cache_body=_clinvar_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_MIRBASE = Resolver(
    name="mirbase",
    subkey=lambda source: "rnacentral",
    url=_mirbase_url,
    exists=_mirbase_exists,
    cache_body=_mirbase_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
)

_GENENAMES = Resolver(
    name="genenames",
    subkey=lambda source: "symbol",
    url=_genenames_url,
    exists=_genenames_exists,
    cache_body=_genenames_cache_body,
    species_ok=_species_agnostic,
    retired=_genenames_retired,
    successor_kind=_genenames_successor_kind,
)

_OPENTARGETS = Resolver(
    name="opentargets",
    subkey=lambda source: "target",
    url=_opentargets_url,
    exists=_opentargets_exists,
    cache_body=_opentargets_cache_body,
    species_ok=_species_agnostic,
    retired=_never_retired,
    body=_opentargets_body,
)

_RESOLVERS = {
    "ols": _OLS,
    "ensembl": _ENSEMBL,
    "uniprot": _UNIPROT,
    "mutalyzer": _MUTALYZER,
    "dbsnp": _DBSNP,
    "pdb": _PDB,
    "chembl": _CHEMBL,
    "reactome": _REACTOME,
    "interpro": _INTERPRO,
    "rfam": _RFAM,
    "uniparc": _UNIPARC,
    "complexportal": _COMPLEXPORTAL,
    "wikipathways": _WIKIPATHWAYS,
    "prosite": _PROSITE,
    "refseq": _REFSEQ,
    "clinvar": _CLINVAR,
    "mirbase": _MIRBASE,
    "genenames": _GENENAMES,
    "opentargets": _OPENTARGETS,
}


def _remote_cache_name(ident: str) -> str:
    """The cache file name for ``ident``: ``<safe_ident>-<hash>.json``.

    ``_safe_ident`` alone maps different ids to one name (``c.100+5del`` and
    ``c.100_5del``; ``tp53`` and ``TP53`` on a case-insensitive file system), so
    the name ends with the first 12 hex characters of the SHA-256 of the exact
    id, UTF-8 encoded. R and JavaScript build the same name.
    """
    digest = hashlib.sha256(ident.encode("utf-8")).hexdigest()[:12]
    return f"{_safe_ident(ident)}-{digest}.json"


def _remote_cache_path(resolver_name: str, subkey: str, ident: str) -> Path:
    """On-disk path for a cached remote response."""
    return cache_dir() / "remote" / resolver_name / subkey / _remote_cache_name(ident)


def _post_existence(
    resolver: Resolver, source: Source, ident: str, body: dict | None, species
) -> tuple[bool, str | None, str | None]:
    """The answer for an id already confirmed to exist: species then retirement."""
    if not resolver.species_ok(source, ident, body, species):
        return False, None, SPECIES_MISMATCH
    is_retired, successor = resolver.retired(source, ident, body)
    if is_retired:
        return False, successor, NOT_CURRENT
    return True, None, None


def _verdict(
    resolver: Resolver,
    source: Source,
    ident: str,
    status: int,
    body: dict | None,
    species,
) -> tuple[bool, str | None, str | None]:
    """``(valid, successor, reason)`` from one response.

    Raises ``RemoteError`` if the response does not decide. An absent id whose
    own prefix names another species than the one asked for (Ensembl) is
    ``"species_mismatch"``, which outranks ``"not_found"``.
    """
    if not resolver.exists(status, body):
        if not _species_ok(source, ident, species):
            return False, None, SPECIES_MISMATCH
        if resolver.inactive(status, body):
            return False, None, NOT_CURRENT
        return False, None, NOT_FOUND
    return _post_existence(resolver, source, ident, body, species)


def _remote_lookup(
    resolver: Resolver,
    source: Source,
    ident: str,
    species=None,
    refresh: bool = False,
    on_error: str = "raise",
) -> tuple[bool | None, str | None, str | None, str | None, str | None]:
    """Return ``(valid, suggestion, fetched_at, error, reason)`` for ``ident``.

    An id that exists, matches ``species``, and is not obsolete is valid with no
    suggestion. An id that exists but is obsolete is not valid and carries its
    successor as the suggestion. An id that is absent or belongs to another
    species is not valid with no suggestion. ``fetched_at`` is the UTC stamp of
    the response the answer came from, whether freshly fetched or read from the
    cache, so a caller can report when the check actually happened.

    The cache is keyed by id only; species is compared at read time against the
    cached body, so one cached response answers any species. ``refresh`` skips
    the cache and refetches; a cached response older than ``BIOBOUNCER_REMOTE_TTL``
    seconds is refetched too, and so is a cached entry the current check
    cannot read (one an older version wrote). An indeterminate status, a 200
    response without the field the check reads, or an exhausted-retry network
    failure raises before the cache is written, so a response that gives no
    definite answer is never persisted. When ``on_error`` is ``"indeterminate"``
    that failure is caught and returned as ``(None, None, <stamp>, <message>,
    None)`` instead, so one unreachable id does not unwind the whole batch.
    ``reason`` is None for a valid id, else ``"species_mismatch"``,
    ``"not_current"``, or ``"not_found"`` (see ``_verdict``).
    """
    path = _remote_cache_path(resolver.name, resolver.subkey(source), ident)
    if not refresh and path.is_file():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            status, body = cached["status"], cached.get("body")
            fetched_at = cached.get("fetched_at")
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError, OSError):
            pass  # A corrupt or partial cache file is ignored and refetched.
        else:
            if not _is_stale(fetched_at, _remote_ttl()):
                try:
                    valid, successor, reason = _verdict(
                        resolver, source, ident, status, body, species
                    )
                except RemoteError:
                    pass  # An entry the check cannot read is refetched.
                else:
                    return valid, successor, fetched_at, None, reason
    url = resolver.url(source, ident)
    try:
        if resolver.body is not None:
            status, body = _http_post(url, resolver.body(source, ident))
        else:
            status, body = _http_get(url)
        valid, successor, reason = _verdict(
            resolver, source, ident, status, body, species
        )
    except RemoteError as error:
        if on_error != "indeterminate":
            raise
        # An unreachable or undecidable id is left indeterminate, not cached.
        return None, None, _utc_stamp(), str(error), None
    fetched_at = _utc_stamp()
    _atomic_write_text(
        path,
        json.dumps(
            {
                "status": status,
                "body": resolver.cache_body(status, body),
                "url": _redact_url(url),
                "fetched_at": fetched_at,
            }
        ),
    )
    return valid, successor, fetched_at, None, reason


def _get_resolver(source: Source) -> Resolver:
    """Return the resolver for a source or raise ``NoResolverError``."""
    remote = source.remote
    if not remote or remote.get("resolver") not in _RESOLVERS:
        raise NoResolverError(f"No remote resolver for {source.key!r}.")
    return _RESOLVERS[remote["resolver"]]


def _max_workers() -> int:
    """Concurrent remote lookups, from ``BIOBOUNCER_REMOTE_WORKERS`` (default 1).

    One means sequential, which keeps the offline test suite and the shared test
    cases deterministic. A larger value checks a big column faster; per-host
    politeness still applies through the rate limiter.
    """
    raw = os.environ.get("BIOBOUNCER_REMOTE_WORKERS")
    if not raw:
        return 1
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


_PROGRESS_MIN = 50  # only show progress for a batch at least this large


class _NullProgress:
    def update(self, n: int = 1) -> None:
        pass

    def close(self) -> None:
        pass


class _StderrProgress:
    """A minimal fallback progress counter on stderr when tqdm is absent."""

    def __init__(self, total: int) -> None:
        self._total = total
        self._done = 0

    def update(self, n: int = 1) -> None:
        self._done += n
        print(
            f"\rbiobouncer: checked {self._done}/{self._total}",
            end="",
            file=sys.stderr,
            flush=True,
        )

    def close(self) -> None:
        print("", file=sys.stderr)


def _make_progress(total: int, enabled: bool):
    """A progress reporter for a large concurrent batch, else a no-op.

    Nothing is shown for a small batch, a sequential run, or a non-interactive
    stderr, so scripts and the test suite stay silent. tqdm is used when it is
    importable; otherwise a plain stderr counter is.
    """
    if not enabled or total < _PROGRESS_MIN or not sys.stderr.isatty():
        return _NullProgress()
    try:
        from tqdm import tqdm
    except ModuleNotFoundError:  # pragma: no cover - optional, interactive only
        return _StderrProgress(total)
    return tqdm(total=total, desc="biobouncer remote", unit="id")  # pragma: no cover


def _resolve_ids(
    resolver: Resolver,
    source: Source,
    ids: list[str],
    species,
    refresh: bool = False,
    on_error: str = "raise",
) -> dict[str, tuple[bool | None, str | None, str | None, str | None, str | None]]:
    """Resolve each id to ``(valid, successor, fetched_at, error, reason)``.

    Sequential by default. With ``BIOBOUNCER_REMOTE_WORKERS`` above one, the lookups
    run on a bounded thread pool: the work is I/O-bound, the check logic is pure
    and per-id, and each id writes its own cache file, so concurrency only reorders
    the network and never changes an answer. The returned mapping is keyed by id,
    so input order is restored by the caller regardless of completion order.
    """
    workers = _max_workers()
    if workers == 1 or len(ids) <= 1:
        return {
            ident: _remote_lookup(resolver, source, ident, species, refresh, on_error)
            for ident in ids
        }
    results: dict[
        str, tuple[bool | None, str | None, str | None, str | None, str | None]
    ] = {}
    progress = _make_progress(len(ids), enabled=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                _remote_lookup, resolver, source, ident, species, refresh, on_error
            ): ident
            for ident in ids
        }
        try:
            for future in concurrent.futures.as_completed(futures):
                results[futures[future]] = future.result()
                progress.update(1)
        finally:
            progress.close()
    return results


RemoteVerdict = tuple[
    "bool | None",
    "str | None",
    "str | None",
    "str | None",
    "str | None",
    "str | None",
    "str | None",
]


def _plan(source: Source, item: str) -> tuple[str, str | None, str | None]:
    """How to answer one input: ``(kind, lookup id, form)``.

    ``kind`` is ``"id"`` for a well-formed input, ``"repair"`` for an input whose
    format repair is looked up, and ``"none"`` for an input with no repair.
    ``form`` is the normalized form (for ``"id"``) or the repair candidate (for
    ``"repair"``); ``lookup`` is its base id, which the resolver checks.
    """
    trimmed = trim(item)
    canonical = canonical_form(source, trimmed)
    if trimmed == item and canonical is not None:
        return "id", base_id(source, canonical), canonical
    candidate = canonical if canonical is not None else _suggest(source, trimmed)
    if candidate is None:
        return "none", None, None
    return "repair", base_id(source, candidate), candidate


def remote_verdicts(
    source: Source,
    items: list[str],
    species=None,
    refresh: bool = False,
    on_error: str = "raise",
) -> list[RemoteVerdict]:
    """Return ``(valid, normalized, suggestion, kind, reason, fetched_at, error)``.

    A well-formed input is looked up by its base id; one that exists is valid with
    its normalized form, and one that exists but is retired is invalid with its
    successor as the suggestion. An input with surrounding whitespace, or one
    that fails the pattern, is invalid; its format repair (the trimmed value, or
    the case, padding, or CURIE fix) is looked up, and when the repair exists it
    is the suggestion (kind ``"format"``), or when it is retired its successor
    is (kind ``"replaced"``, or ``"format"`` for a genenames case answer). When
    ``species`` is given, an id that exists but belongs to a different species
    is not valid. ``fetched_at`` is the UTC stamp of the response the id's
    answer came from, or None for a missing input or one that was never
    fetched. ``refresh`` skips any cached response and refetches. Under
    ``on_error="indeterminate"`` a well-formed id whose lookup could not
    complete is ``valid=None`` with the failure message in ``error``; an input
    that is malformed stays invalid regardless.

    The reason of an input with whitespace, or one that fails the pattern, is
    ``"wrong_prefix"`` or ``"malformed"`` whatever its repair's lookup gives. A
    well-formed input takes the reason of its own lookup (see ``_verdict``),
    except that a successor of kind ``"format"`` (a genenames case answer)
    makes it ``"malformed"``.
    """
    resolver = _get_resolver(source)
    _remote_ttl()  # Warn about a bad BIOBOUNCER_REMOTE_TTL even before any cache hit.
    plans: list[tuple[str, str | None, str | None] | None] = []
    need: set[str] = set()
    for item in items:
        if item is None:
            plans.append(None)
            continue
        plan = _plan(source, item)
        plans.append(plan)
        if plan[1] is not None:
            need.add(plan[1])
    resolved = (
        _resolve_ids(resolver, source, sorted(need), species, refresh, on_error)
        if need
        else {}
    )
    verdicts: list[RemoteVerdict] = []
    for item, plan in zip(items, plans, strict=True):
        if plan is None:
            verdicts.append((None, None, None, None, None, None, None))
            continue
        kind, lookup, form = plan
        if kind == "none":
            reason = malformed_reason(source, item)
            verdicts.append((False, None, None, None, reason, None, None))
            continue
        valid, successor, fetched_at, error, reason = resolved.get(
            lookup, (False, None, None, None, NOT_FOUND)
        )
        successor_kind = (
            resolver.successor_kind(lookup, successor) if successor else None
        )
        if kind == "id":
            if successor_kind == FORMAT:
                reason = MALFORMED
            if error is not None:
                # The id's own lookup could not be determined.
                verdicts.append((None, None, None, None, None, fetched_at, error))
            elif valid:
                verdicts.append((True, form, None, None, None, fetched_at, None))
            else:
                verdicts.append(
                    (False, None, successor, successor_kind, reason, fetched_at, None)
                )
            continue
        # A malformed input is invalid regardless. Its repair is suggested when it
        # exists, or its successor when the repair is retired; a failed lookup
        # leaves it invalid with no suggestion.
        reason = malformed_reason(source, item)
        if error is None and valid:
            verdicts.append((False, None, form, FORMAT, reason, fetched_at, None))
        elif error is None and successor:
            verdicts.append(
                (False, None, successor, successor_kind, reason, fetched_at, None)
            )
        else:
            verdicts.append((False, None, None, None, reason, fetched_at, None))
    return verdicts
