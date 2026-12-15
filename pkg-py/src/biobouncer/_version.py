"""The package version and the User-Agent sent with every HTTP request."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

# Read from the package metadata, so pyproject.toml is the only place the
# version is declared.
try:
    __version__ = version("biobouncer")
except PackageNotFoundError:  # pragma: no cover - running from an uninstalled tree
    __version__ = "0.0.0+unknown"

_USER_AGENT = f"biobouncer/{__version__} (+https://github.com/samuelbharti/biobouncer)"
