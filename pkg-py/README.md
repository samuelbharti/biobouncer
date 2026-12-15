# biobouncer <img src="https://raw.githubusercontent.com/samuelbharti/biobouncer/main/pkg-r/man/figures/logo.png" align="right" height="150" alt="biobouncer logo" />

<!-- badges: start -->
[![Lifecycle: stable](https://img.shields.io/badge/lifecycle-stable-brightgreen.svg)](https://lifecycle.r-lib.org/articles/stages.html#stable)
[![PyPI](https://img.shields.io/pypi/v/biobouncer)](https://pypi.org/project/biobouncer/)
[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.21346522-1682D4)](https://doi.org/10.5281/zenodo.21346522)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/samuelbharti/biobouncer/blob/main/LICENSE)
<!-- badges: end -->

> biobouncer checks gene symbols, ontology terms, variant formats, and database
> identifiers, and gives the same verdict for the same input in **R**,
> **Python**, and **JavaScript**.


This is the Python package. The [R package](https://www.samuelbharti.com/biobouncer/r/)
and the [JavaScript package](https://www.samuelbharti.com/biobouncer/js/) are built
from the same repository.

## Install

```sh
pip install biobouncer
```

The framework adapters are optional extras:

```sh
pip install "biobouncer[adapters]"   # pandera and pydantic
pip install "biobouncer[gx]"         # Great Expectations
pip install "biobouncer[narwhals]"   # column checks over pandas, polars, or pyarrow
```

The Shiny for Python rule, `biobouncer.shiny.id_rule()`, needs no extra. It
plugs into `InputValidator.add_rule()` from `shiny_validate`.

## Usage

```python
import biobouncer

# List what can be checked.
biobouncer.sources()

# pattern mode: is the string well-formed?
biobouncer.check_id(["MONDO:0005148", "mondo:5148"], source_db="mondo")

# cache mode: does the id exist in a pinned snapshot, offline?
biobouncer.check_id("MONDO:0005148", source_db="mondo", how="cache", version="sample")
```

`check_id()` returns a list of `Result` records, one per input, in the order given.
A missing input stays missing and never turns into a silent `False`.

To validate and clean a whole column in one call:

```python
r = biobouncer.report(["MONDO:0005148", "mondo:5148", "NOTANID", None], source_db="mondo")

r.summary
# {'total': 4, 'valid': 1, 'invalid': 2, 'repairable': 1, 'missing': 1, 'indeterminate': 0}

r.repair()  # substitute the repairable values, leave everything else alone
# ['MONDO:0005148', 'MONDO:0005148', 'NOTANID', None]

r.to_frame()  # a verdict table (pandas, polars, or pyarrow via narwhals)
#            input  valid     normalized     suggestion suggestion_kind     reason error
# 0  MONDO:0005148   True  MONDO:0005148            NaN             NaN        NaN  None
# 1     mondo:5148  False            NaN  MONDO:0005148          format  malformed  None
# 2        NOTANID  False            NaN            NaN             NaN  malformed  None
# 3            NaN   None            NaN            NaN             NaN        NaN  None
```

`suggestion_kind` names the kind of correction. `format` is the same id in its
canonical form, `replaced` the successor of a retired id, and `alias` the
approved symbol for an HGNC alias. `repair()` applies these three. `nearest` is
an edit-distance guess, which `repair()` applies only with `fuzzy=True`.

`reason` says why a value is invalid: `wrong_prefix` (another source's CURIE,
such as `GO:0006915` in a `mondo` column), `malformed`, `species_mismatch`,
`not_current` (retired, obsolete, or a previous symbol), or `not_found`. A
valid or missing value has no reason.

Checks run in four modes: `pattern` (offline shape), `cache` (offline existence
against a pinned snapshot), `remote` (live existence against the source API), and
`existence` (snapshot if one answers, else remote, else pattern). The full HGNC
set ships with the package, so HGNC cache checks work with no setup and no
network. For the other snapshot sources, `biobouncer.pull()` downloads a full
dated snapshot. A small `sample` snapshot of each ships for tests and examples,
and cache mode reads it only when asked for with `version="sample"`.

There is also a `biobouncer` command line tool that exits non-zero on any invalid
input, for use in a pipeline or in CI.

## Documentation

Full documentation is at
[samuelbharti.com/biobouncer/py](https://www.samuelbharti.com/biobouncer/py/),
including the source list, the caching and snapshot guide, and the adapter
reference.

## Contributing

See [CONTRIBUTING.md](https://github.com/samuelbharti/biobouncer/blob/main/CONTRIBUTING.md),
or [open an issue](https://github.com/samuelbharti/biobouncer/issues) for a bug or
a source request.

## Acknowledgements

Barret Schloerke and Carson Sievert are the thesis advisors for this work.
Posit Software, PBC funded early work on this package and holds copyright
together with the author.

## Citation

If you use biobouncer in your work, please cite it. The DOI above always resolves
to the latest release; see
[CITATION.cff](https://github.com/samuelbharti/biobouncer/blob/main/CITATION.cff)
for the current version and a per-version DOI.

## License

MIT. See
[LICENSE](https://github.com/samuelbharti/biobouncer/blob/main/LICENSE).
