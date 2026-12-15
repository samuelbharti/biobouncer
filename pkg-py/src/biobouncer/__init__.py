"""biobouncer: validate biological identifiers and inputs.

``check_id`` returns one ``Result`` per input and ``is_valid_id`` returns just
the ``valid`` field of each: ``True``, ``False``, or ``None``. ``report``
checks a whole column and can repair it. ``sources`` and ``source_info`` list
what can be checked.

The ``how`` argument picks one of four modes. ``pattern`` checks the shape of
an id, offline. ``cache`` looks the id up in a pinned snapshot, also offline.
``remote`` looks it up in the source API. ``existence`` answers from an
installed snapshot when there is one, else from ``remote``, else from
``pattern``.
"""

from __future__ import annotations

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
from ._species import SpeciesIgnoredWarning, UnknownSpeciesError
from ._version import __version__
from .core import InvalidModeError, check_id, is_valid_id
from .report import Report, report
from .schema import SCHEMA_VERSION
from .synthetic import synthesize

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
    "SpeciesIgnoredWarning",
    "UnknownSourceError",
    "UnknownSpeciesError",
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
