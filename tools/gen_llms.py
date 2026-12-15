#!/usr/bin/env python3
"""Generate the llms.txt index and the llms-full.txt full-context file.

An agent asked to validate or clean a column of identifiers has no single file
that describes biobouncer. The docs are spread across a pkgdown site, a MkDocs
site, a TypeDoc site, and several READMEs. The llms.txt convention
(https://llmstxt.org) closes
that gap: a short curated index, and a full file an agent can paste as context.

llms-full.txt is the Python documentation pages concatenated behind a generated
header, so it is regenerated from the docs, not hand-written. A
hand-written copy would drift the first time a page or the API changed. Run

    python tools/gen_llms.py

to rewrite both files, and

    python tools/gen_llms.py --check

to fail if the committed files are stale, which the docs workflow runs on every
pull request. Both files are Python-led with a compact R and JavaScript map,
because the three packages return the same verdict for the same input by
construction and the R or JavaScript prose would only repeat what the Python
pages already say.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "pkg-py" / "docs"
OUT_DIR = ROOT / "docs-hub"

SITE = "https://www.samuelbharti.com/biobouncer"
REPO = "https://github.com/samuelbharti/biobouncer"
PYPI = "https://pypi.org/project/biobouncer"
CRAN = "https://cran.r-project.org/package=biobouncer"
NPM = "https://www.npmjs.com/package/biobouncer"

# The prose pages, in reading order. reference.md is skipped: it is only
# mkdocstrings ::: directives, not prose an agent can read.
PAGES = [
    "index.md",
    "guide.md",
    "report.md",
    "examples.md",
    "sample-sheet.md",
    "pipelines.md",
    "api-input.md",
    "variants.md",
    "cli.md",
    "sources.md",
]

# Docs pages left out of llms-full.txt on purpose. Every other page in
# pkg-py/docs has to be listed in PAGES, so a new page cannot be forgotten.
SKIPPED = {"reference.md"}


def package_version() -> str:
    """The version in pyproject.toml, read the way check_versions.py reads it."""
    text = (ROOT / "pkg-py" / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if match is None:
        sys.exit("could not read the version from pkg-py/pyproject.toml")
    return match.group(1)


def source_count() -> int:
    """The number of sources, counted from the canonical specs, never hard-coded."""
    return len(list((ROOT / "shared" / "sources").glob("*.yaml")))


def page_url(name: str) -> str:
    """The deployed URL of a docs page. MkDocs serves directory URLs by default."""
    stem = Path(name).stem
    return f"{SITE}/py/" if stem == "index" else f"{SITE}/py/{stem}/"


def rewrite_links(text: str) -> str:
    """Turn relative MkDocs links into the absolute URLs they deploy to.

    A link like `(guide.md#modes)` only resolves inside the MkDocs site, so in
    the concatenated file it is rewritten to the hosted page and anchor. Links
    inside fenced code blocks are left alone.
    """
    out, in_fence = [], False
    link = re.compile(r"\]\((?!https?://)([a-z_]+)\.md(#[^)]*)?\)")

    def replace(match: re.Match) -> str:
        anchor = match.group(2) or ""
        return f"]({page_url(match.group(1) + '.md')}{anchor})"

    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(line)
        elif in_fence:
            out.append(line)
        else:
            out.append(link.sub(replace, line))
    return "\n".join(out)


def header(version: str, sources: int) -> str:
    """The generated preamble of llms-full.txt: what biobouncer is and how to call it."""
    return f"""# biobouncer

> biobouncer checks gene symbols, ontology terms, variant formats, and database
> identifiers, and gives the same verdict for the same input in Python, R, and
> JavaScript.

Version {version}. {sources} sources.

biobouncer checks a single value or a whole column. It runs offline by default
and has no required heavy dependencies. The Python, R, and JavaScript packages
share one source spec and one conformance corpus, so the API below applies to
all three.

## Install

```bash
# Python
pip install biobouncer
```

```r
# R
install.packages("biobouncer")
```

```bash
# JavaScript
npm install biobouncer
```

## The four modes

`check_id(..., how=)` selects how strict and how online the check is.

| mode | checks | network |
|------|--------|---------|
| `pattern` | the shape of the string (default) | offline |
| `cache` | that the id exists in a pinned local snapshot | offline |
| `remote` | that the id exists in the source today | live |
| `existence` | a snapshot for the given `version`, else remote, else pattern | offline when a snapshot answers, else live |

With no `version` argument, cache mode uses the source's pinned default snapshot,
else the newest pulled snapshot. The bundled `sample` snapshots answer only when
asked for with `version="sample"`. `hgnc` ships a full, dated snapshot, so
`how="cache"` works offline with no download for it. `pull()` downloads a fresh
snapshot for any other source, or updates an existing one.

## The result

Every check returns one record per input, in order, with these fields:
`input`, `valid`, `normalized`, `suggestion`, `suggestion_kind`, `reason`,
`source_db`, `version`, `species`, `how`, `error`. A missing input keeps `valid`
empty and never turns into a silent `False`. `suggestion` holds the repaired
form of a wrong but fixable id, and `suggestion_kind` says what it is: `format`,
`replaced`, `alias`, or `nearest`, an edit-distance guess that `repair()`
applies only with `fuzzy=True`. `reason` says why an invalid id failed:
`wrong_prefix`, `malformed`, `species_mismatch`, `not_current`, or `not_found`.
`how` names the mode that answered.

## Python, R, and JavaScript

The core API is identical. A few names carry a package prefix in R, and
JavaScript uses camelCase:

| Python | R | JavaScript |
|--------|---|------------|
| `check_id`, `is_valid_id` | `check_id`, `is_valid_id` | `checkId`, `isValidId` |
| `sources`, `source_info` | `sources`, `source_info` | `sources`, `sourceInfo` |
| `report`, `Report.repair` | `report_id`, `repair_id` | `report`, `Report.repair` |
| `synthesize` | `synthesize_ids` | `synthesize` |
| `pull` | `biobouncer_pull` | `pull` |
| `snapshots` | `biobouncer_snapshots` | `snapshots` |
| `cache_dir` | `biobouncer_cache_dir` | `cacheDir` |

In JavaScript a check that needs the network is asynchronous: `remote` mode, and
`existence` mode when no installed snapshot answers it and the source has a
resolver. Use `checkIdAsync`, `isValidIdAsync`, and `reportAsync` for those.
Options are an object, so `how="cache"` becomes `{{ how: "cache" }}`.

The pages below are the Python documentation. Read a Python function name through
the table above to get its R or JavaScript equivalent; the arguments and the
verdict are the same.
"""


def agent_section() -> str:
    """The closing section, so the full file also explains how an agent should use it."""
    return f"""## Using biobouncer from an AI agent

Point your agent at this file so it knows the API, then ask it to validate or
clean a data file. The agent can install biobouncer with the commands above.

Example prompt:

> Read {SITE}/llms-full.txt. Then use biobouncer in Python to validate and repair
> the `gene` column of `data.csv` against `hgnc` in cache mode, write the cleaned
> table to `data_clean.csv`, and preserve the row order.

Cleaning a column takes one call. `report(column, source_db, how="cache")` returns a
report whose `.repair()` substitutes the fixable values and leaves valid, missing,
and unmappable ones untouched, preserving order and length. In R the same call is
`repair_id(column, source_db, how = "cache")`. In JavaScript it is
`report(column, sourceDb, {{ how: "cache" }}).repair()`.
"""


def build_full(version: str, sources: int) -> str:
    """The whole llms-full.txt: header, every prose page, then the agent section."""
    parts = [header(version, sources).rstrip()]
    for name in PAGES:
        body = rewrite_links((DOCS / name).read_text(encoding="utf-8").rstrip())
        parts.append(
            f"<!-- source: pkg-py/docs/{name} ({page_url(name)}) -->\n\n{body}"
        )
    parts.append(agent_section().rstrip())
    return "\n\n---\n\n".join(parts) + "\n"


def build_index(version: str, sources: int) -> str:
    """The curated llms.txt index: a summary and links, no full content."""
    return f"""# biobouncer

> biobouncer checks gene symbols, ontology terms, variant formats, and database
> identifiers across {sources} sources, and gives the same verdict in Python, R,
> and JavaScript. Version {version}.

## Documentation

- [Full context for LLMs]({SITE}/llms-full.txt): the whole API and usage in one file.
- [Overview]({SITE}/): what biobouncer is, with install and a first example.
- [Python documentation]({SITE}/py/): guide, column cleaning, examples, CLI, and API reference.
- [R documentation]({SITE}/r/): reference and vignettes.
- [JavaScript documentation]({SITE}/js/): API reference from the TypeScript types, the README, and guides for checking a CSV file and validating input.

## Use it

- [Install for Python]({PYPI}/): `pip install biobouncer`.
- [Install for R]({CRAN}): `install.packages("biobouncer")`.
- [Install for JavaScript]({NPM}): `npm install biobouncer`.
- [Demos]({REPO}/tree/main/demo): Python and R notebooks and a JavaScript script, the same story over messy data.

## Source

- [Repository]({REPO}): source code, issues, and the shared cross-language spec.
"""


def write(path: Path, content: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def check(path: Path, content: str) -> bool:
    """True if `path` already holds `content` (line endings normalized)."""
    if not path.is_file():
        print(f"  missing: {path.relative_to(ROOT)}")
        return False
    current = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if current == content:
        return True
    print(f"  stale:   {path.relative_to(ROOT)}")
    return False


def main(argv: list[str]) -> int:
    checking = argv == ["--check"]
    if argv and not checking:
        sys.exit(f"usage: {Path(__file__).name} [--check]")

    on_disk = {path.name for path in DOCS.glob("*.md")}
    unlisted = sorted(on_disk - set(PAGES) - SKIPPED)
    missing = sorted(set(PAGES) - on_disk)
    if unlisted or missing:
        for name in unlisted:
            print(f"  pkg-py/docs/{name} is in neither PAGES nor SKIPPED")
        for name in missing:
            print(f"  PAGES lists {name}, which is not in pkg-py/docs")
        sys.exit("update PAGES or SKIPPED in tools/gen_llms.py")

    version, sources = package_version(), source_count()
    files = {
        OUT_DIR / "llms.txt": build_index(version, sources),
        OUT_DIR / "llms-full.txt": build_full(version, sources),
    }

    if checking:
        if all(check(path, content) for path, content in files.items()):
            print("  llms.txt and llms-full.txt are current")
            return 0
        sys.exit("run `python tools/gen_llms.py` and commit the result")

    for path, content in files.items():
        write(path, content)
        print(f"  wrote {path.relative_to(ROOT)} ({len(content.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
