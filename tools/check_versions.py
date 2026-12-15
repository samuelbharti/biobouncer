#!/usr/bin/env python3
"""Check that every declared version agrees.

The R, Python, and JavaScript packages ship as one project and share a single
version, so the number is written in several places. Nothing keeps them in step
on its own, and the one that drifts is usually noticed only after a release is
out, when it cannot be taken back. This script is the check.

Between releases, `main` carries a development version, written the way each
ecosystem writes one. After 0.2.0 that is:

    pkg-r/DESCRIPTION                0.2.0.9000    (R: the last release plus .9000)
    pkg-py/pyproject.toml, uv.lock   0.2.1.dev0    (PEP 440: a dev release of the next one)
    pkg-js/package.json, lock        0.2.1-dev.0   (semver: a prerelease of the next one)

CITATION.cff and the numbered changelog headings keep the last released
version, since they describe what can be cited and installed today.

Run it with no argument to compare the files to each other. It passes when
every file names the same released version, or when the files hold one
consistent development state:

    python tools/check_versions.py

Pass a release tag to also require the files to match what is being released.
A leading "v" is optional, so both forms work. A development version never
matches a tag, so a release cannot ship one:

    python tools/check_versions.py v0.1.1

The release workflow runs it with the tag before it builds anything, which is the
point where a mismatch is still free to fix.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Each entry is a file, the pattern whose first group is its version, and the
# role of that version. The patterns are anchored to the start of a line so a
# version named in prose or in a dependency pin is never picked up by mistake.
#
# The roles say which development form a file carries between releases:
#   r          the R form, 0.2.0.9000
#   py         the PEP 440 form, 0.2.1.dev0
#   js         the semver form, 0.2.1-dev.0
#   released   always the last released version
SOURCES = (
    ("pkg-py/pyproject.toml", r'^version\s*=\s*"([^"]+)"', "py"),
    # uv.lock records the project's own version too, and it is the one that
    # drifts without a sound, because bumping pyproject.toml without re-running
    # `uv lock` leaves it behind.
    ("pkg-py/uv.lock", r'^name = "biobouncer"\nversion = "([^"]+)"', "py"),
    ("pkg-r/DESCRIPTION", r"^Version:\s*(\S+)", "r"),
    ("CITATION.cff", r"^version:\s*(\S+)", "released"),
    # Both changelogs carry an unreleased section at the top between releases, so
    # these match the first heading that starts with a digit and skip it.
    ("CHANGELOG.md", r"^##\s+(\d\S*)", "released"),
    ("pkg-r/NEWS.md", r"^#\s+biobouncer\s+(\d\S*)", "released"),
    # The JS package version. The key is indented in package.json, so the anchor
    # allows leading whitespace. package-lock.json records the same version and
    # drifts the way uv.lock does when package.json is bumped without
    # `npm install`.
    ("pkg-js/package.json", r'^\s*"version":\s*"([^"]+)"', "js"),
    ("pkg-js/package-lock.json", r'^\s*"version":\s*"([^"]+)"', "js"),
)

RELEASE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
DEV_FORMS = {
    "r": re.compile(r"^(\d+\.\d+\.\d+)\.9000$"),
    "py": re.compile(r"^(\d+\.\d+\.\d+)\.dev(\d+)$"),
    "js": re.compile(r"^(\d+\.\d+\.\d+)-dev\.(\d+)$"),
}


def read_version(relative: str, pattern: str) -> str:
    """Return the version `pattern` finds in `relative`, or exit explaining why not."""
    path = ROOT / relative
    if not path.is_file():
        sys.exit(f"{relative}: not found")
    match = re.search(pattern, path.read_text(encoding="utf-8"), re.MULTILINE)
    if match is None:
        sys.exit(f"{relative}: no version matching {pattern!r}")
    return match.group(1).strip().strip('"')


def release_key(version: str) -> tuple[int, int, int]:
    """The (major, minor, patch) of a plain release number, or exit."""
    match = RELEASE.match(version)
    if match is None:
        sys.exit(f"{version} is not a plain release number")
    return tuple(int(part) for part in match.groups())


def check_development(found: dict[str, str]) -> str | None:
    """Describe a consistent development state, or return None if it is not one.

    Every R, Python, and JavaScript file holds its development form; the R form
    names the same last release as CITATION.cff and the changelogs; the Python
    and JavaScript files name the same next version and dev number; and the next
    version comes after the last release.
    """
    released, upcoming, numbers = set(), set(), set()
    for name, pattern, role in SOURCES:
        version = found[name]
        if role == "released":
            released.add(version)
            continue
        match = DEV_FORMS[role].match(version)
        if match is None:
            return None
        if role == "r":
            released.add(match.group(1))
        else:
            upcoming.add(match.group(1))
            numbers.add(match.group(2))
    if len(released) != 1 or len(upcoming) != 1 or len(numbers) != 1:
        return None
    last, following = released.pop(), upcoming.pop()
    if release_key(following) <= release_key(last):
        return None
    return f"development version after {last}, toward {following}"


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        sys.exit(f"usage: {Path(__file__).name} [TAG]")

    found = {name: read_version(name, pattern) for name, pattern, _ in SOURCES}

    expected = None
    if argv:
        expected = argv[0][1:] if argv[0].startswith("v") else argv[0]

    width = max(len(name) for name in found)
    for name, version in found.items():
        print(f"  {name:<{width}}  {version}")
    print()

    distinct = set(found.values())
    if len(distinct) == 1:
        version = distinct.pop()
        if expected is not None and version != expected:
            sys.exit(f"tag is {expected} but the files say {version}")
        print(f"all versions agree: {version}")
        return 0

    state = check_development(found)
    if state is None:
        sys.exit(f"versions disagree: {', '.join(sorted(distinct))}")
    if expected is not None:
        sys.exit(f"tag is {expected} but the files hold a {state}")
    print(f"all versions agree: {state}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
