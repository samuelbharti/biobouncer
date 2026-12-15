# biobouncer (R package) <img src="man/figures/logo.png" align="right" height="150" alt="biobouncer logo" />

<!-- badges: start -->
[![Lifecycle: stable](https://img.shields.io/badge/lifecycle-stable-brightgreen.svg)](https://lifecycle.r-lib.org/articles/stages.html#stable)
[![CRAN status](https://www.r-pkg.org/badges/version/biobouncer)](https://CRAN.R-project.org/package=biobouncer)
[![CRAN downloads](https://cranlogs.r-pkg.org/badges/grand-total/biobouncer)](https://CRAN.R-project.org/package=biobouncer)
[![r-universe](https://samuelbharti.r-universe.dev/badges/biobouncer)](https://samuelbharti.r-universe.dev/biobouncer)
[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.21346522-1682D4)](https://doi.org/10.5281/zenodo.21346522)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/samuelbharti/biobouncer/blob/main/LICENSE)
<!-- badges: end -->

Validate gene symbols, ontology terms, variant formats, and database
accessions from R. Checks run offline against identifier patterns and pinned
snapshots, or live against the source, and give the same answer as the
companion Python and JavaScript packages for the same input.

`pattern` mode covers all 50 sources, `cache` mode the 13 that ship a
snapshot, and `remote` mode the 41 with a live resolver. `pattern` and `cache`
run offline, `remote` checks the live source, and `existence` reads a snapshot
when one is installed, falls back to remote, and falls back again to pattern
for a source with no resolver.

Documentation is at <https://www.samuelbharti.com/biobouncer/r/>. The Python and
JavaScript packages are documented from
<https://www.samuelbharti.com/biobouncer/>.

## Installation

Install from CRAN:

```r
install.packages("biobouncer")

# development version from GitHub (package is in the pkg-r/ subdirectory)
pak::pak("samuelbharti/biobouncer/pkg-r")
```

R-universe also serves prebuilt binaries of the latest release:
`install.packages("biobouncer", repos = "https://samuelbharti.r-universe.dev")`.

## Usage

```r
library(biobouncer)

# List what can be checked.
sources()
source_info()

# pattern mode: is the string well-formed?
check_id(c("MONDO:0005148", "mondo:5148", "GO:0006915"), source_db = "mondo")

# cache mode: does the id exist in a snapshot? The full HGNC set ships with
# the package. For mondo, pull a snapshot first, or name the small bundled
# sample.
check_id(c("TP53", "MLL"), source_db = "hgnc", how = "cache")
check_id("MONDO:0005148", source_db = "mondo", how = "cache", version = "sample")

# Snapshot management.
biobouncer_snapshots()
biobouncer_cache_dir()
biobouncer_pull("go") # download a full snapshot into the cache directory

# Just the valid column: TRUE, FALSE, or NA.
is_valid_id("P04637", source_db = "uniprot")
```

`check_id()` returns a tibble with one row per input and the columns `input`,
`valid`, `normalized`, `suggestion`, `suggestion_kind`, `reason`, `source_db`,
`version`, `species`, `how` (the mode that gave the answer), and `error` (why a
remote check was left indeterminate, else `NA`).

`suggestion_kind` says what the suggestion is. `format` is the same id in its
canonical form, `replaced` the successor of a retired id, and `alias` the
approved symbol for an HGNC alias. `repair_id()` applies these three. `nearest`
is an edit-distance guess, which `repair_id()` applies only with
`fuzzy = TRUE`.

`reason` says why a value is invalid: `wrong_prefix` (another source's CURIE,
such as `GO:0006915` in a `mondo` column), `malformed`, `species_mismatch`,
`not_current` (retired, obsolete, or a previous symbol), or `not_found`. A
valid or missing value has no reason.

In `cache` mode with no `version`, the check reads the source's pinned snapshot
or the newest one `biobouncer_pull()` downloaded. It never falls back to the
small bundled sample; pass `version = "sample"` to check against that.

## Validation frameworks

The adapters call the same checks as `check_id()`, so they give the same
answers.

```r
# checkmate style: check, assert, or test. A failure names the value and its
# suggestion: 'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148?
check_valid_id(c("MONDO:0005148", "mondo:5148"), "mondo")
assert_valid_id("MONDO:0005148", "mondo")
test_valid_id("MONDO:0005148", "mondo")

# shinyvalidate rule.
iv <- shinyvalidate::InputValidator$new()
iv$add_rule("term", sv_biobouncer("mondo"))

# Data-frame validation. id_predicate() returns an elementwise predicate.
is_mondo <- id_predicate("mondo")

# assertr:
df |> assertr::assert(is_mondo, term)

# validate:
rules <- validate::validator(good_terms = is_mondo(term))
validate::confront(df, rules)
```

## Contributing

See [`CONTRIBUTING.md`](https://github.com/samuelbharti/biobouncer/blob/main/CONTRIBUTING.md).

## License

MIT. See [`LICENSE`](https://github.com/samuelbharti/biobouncer/blob/main/LICENSE).
