"""biobouncer: validate biological identifiers and inputs.

``check_id`` returns one ``Result`` per input and ``is_valid_id`` returns just
the verdicts. ``report`` checks a whole column and can repair it. ``sources``
and ``source_info`` list what can be checked.

The ``how`` argument picks one of four modes. ``pattern`` checks the shape of
an id, offline. ``cache`` looks the id up in a pinned snapshot, also offline.
``remote`` looks it up in the source API. ``existence`` uses a snapshot when
one is installed for the requested version, falls back to ``remote`` when
there is none, and falls back to ``pattern`` for a source with no resolver.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from ._cache import (
    InvalidVersionError,
    MissingSnapshotError,
    MissingVersionError,
    NoBuilderError,
    cache_dir,
    pull,
    snapshots,
)
from ._deps import MissingDependencyError
from ._registry import UnknownSourceError, source_info, sources
from ._remote import NoResolverError, RemoteError
from ._result import Result
from .core import InvalidModeError, check_id, is_valid_id
from .report import Report, report
from .schema import SCHEMA_VERSION
from .synthetic import synthesize

# Single-sourced from the package metadata (pyproject.toml), so the version is
# declared in exactly one place.
try:
    __version__ = version("biobouncer")
except PackageNotFoundError:  # pragma: no cover - running from an uninstalled tree
    __version__ = "0.0.0+unknown"

__all__ = [
    "SCHEMA_VERSION",
    "InvalidModeError",
    "InvalidVersionError",
    "MissingDependencyError",
    "MissingSnapshotError",
    "MissingVersionError",
    "NoBuilderError",
    "NoResolverError",
    "RemoteError",
    "Report",
    "Result",
    "UnknownSourceError",
    "cache_dir",
    "check_id",
    "is_valid_id",
    "pull",
    "report",
    "snapshots",
    "source_info",
    "sources",
    "synthesize",
    "__version__",
]
