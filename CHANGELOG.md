# Changelog

All notable changes to biobouncer are recorded here. The R, Python, and
JavaScript packages share one version, so one changelog covers all three.
`pkg-r/NEWS.md` repeats the entries for CRAN.

## Unreleased

## 0.3.0

### Changed

- Python 3.10 or newer is required. Python 3.9 reached its end of life in
  October 2025.
- Remote mode marks more ids as not current, matching what cache mode already
  says:
  - A mis-cased HGNC symbol is invalid, with the approved symbol as the
    suggestion. genenames.org matches symbols without case, so `tp53` used to
    pass.
  - A UniProt secondary accession is invalid, with the primary accession as the
    suggestion, so `Q15086` suggests `P04637`.
  - A withdrawn dbSNP rsID is invalid.
- A 200 response that lacks the field the check reads, such as an outage page or
  a GraphQL error, now raises the remote error, or leaves the id indeterminate
  under `on_error = "indeterminate"`. It is never cached. It used to count as
  absent, and that answer stayed in the cache.
- Remote cache file names carry a hash of the exact id, so two ids that differ
  only in punctuation or case no longer share one answer. Answers cached by an
  earlier version are fetched again once.
- Cache-mode suggestions: a lowercase or unpadded retired id reaches its
  successor (`go:0006917` suggests `GO:0006915`), an HGNC previous symbol matches
  without case (`mll` suggests `KMT2A`), and a retired id with no successor gets
  no edit-distance guess.
- `pull()` and `biobouncer_pull()` leave obsolete terms out of an OBO snapshot
  and write a retired map from `replaced_by` and `alt_id`. A download that holds
  no identifiers raises an error and writes nothing.
- `synthesize()` and `synthesize_ids()` check their counts, return exactly the
  counts asked for, and accept only `pattern` and `cache` mode, so they never
  reach the network.
- Input values: a boolean raises an error in every language, and a whole number
  is checked as plain digits (`100000`, not `1e+05` in R or `100000.0` in
  Python). In Python, pyarrow nulls and numpy NaN count as missing, and a data
  frame, a 2-D array, or a bytes value raises `TypeError`. In JavaScript, a finite
  number or a bigint is checked as its decimal string, `NaN` counts as missing,
  any other value that is not a string, `null`, or `undefined` raises
  `TypeError`, and `report()` takes an array.
- The default snapshot version compares versions in natural order, so `3.10.0`
  is newer than `3.9.0`.
- Cache mode on a source with no snapshot builder says that cache mode is not
  available for it and lists the modes it supports.
- A `BIOBOUNCER_REMOTE_TTL` that is not a number of seconds gives a warning and
  is treated as no expiry.
- Every suggestion carries a `suggestion_kind`: `format` (the same id in its
  canonical form), `replaced` (the successor of a retired, merged, obsolete, or
  secondary id, or of a previous HGNC symbol), `alias` (the approved symbol for
  an HGNC alias), or `nearest` (an edit-distance guess). The result schema is
  version 3, with `suggestion_kind` after `suggestion`. A suggestion that takes
  more than one step has the kind of its last step that is not `format`.
- `repair()` applies `format`, `replaced`, and `alias` suggestions and leaves a
  `nearest` guess alone, since the nearest gene symbol to a typo can be a
  different gene. `fuzzy = TRUE` (Python `fuzzy=True`) applies it as well. The
  `repairable` count leaves out `nearest` suggestions, and `synthesize()` sorts
  a value whose only suggestion is `nearest` as invalid.
- Cache mode with no `version` reads the source's pinned snapshot, else the
  newest downloaded one. It no longer falls back to the bundled `sample`: with
  nothing else installed it raises the missing-snapshot error, "No snapshot of
  'mondo' is installed. Run pull('mondo') to download one, or pass
  version='sample' to use the small bundled sample."
- Existence mode picks its snapshot the same way. A named `version` that is not
  installed raises the missing-snapshot error and never goes remote. The
  result's `how` names the mode that answered (`cache`, `remote`, or `pattern`).
- `species` accepts the species name, its common name (`human`, `mouse`), or an
  NCBI taxon id as a number or a string of digits, in any case, and the result
  holds the canonical name. Any other value raises an unknown-species error that
  lists what the source accepts. A species given for a source that does not
  check species is dropped from the result with one warning per call.
- An input with leading or trailing whitespace, including a no-break space or a
  byte order mark, is invalid with the trimmed value (or its repair) as a
  `format` suggestion.
- A versioned Ensembl id (`ENSG00000139618.15`) and a UniProt isoform
  (`P04637-2`) are valid. Cache and remote modes look up the base id, and the
  species check reads it.
- An HGVS protein change in one-letter codes (`NP_000537.3:p.R175H`) is valid,
  and `normalized` gives the three-letter form (`NP_000537.3:p.Arg175His`).
  Remote mode sends the three-letter form to Mutalyzer.
- HGNC alias symbols get the kind `alias`. The retired map beside a snapshot
  takes an optional third field, `alias`, and `pull()` writes it for HGNC.
- In remote mode, a malformed input whose repaired form is retired suggests the
  successor, so `GO_0006917` suggests `GO:0006915`.
- Adapter error messages name the suggestion: "'MLL' is not a valid hgnc id;
  did you mean KMT2A?"
- `is_valid_id()` and every adapter take `on_error` and `refresh`. Under
  `on_error = "indeterminate"`, an id whose remote check could not complete is
  `None` in `is_valid_id()` (`NA` in R, `null` in JavaScript) and fails an
  adapter check.
- With `NCBI_API_KEY` set, only E-utilities requests carry the key and go at
  ten a second. Requests to other NCBI services, such as the dbSNP API, stay at
  three a second.
- Python CLI: the text output shows the kind after the suggestion, the TSV
  output has a `suggestion_kind` column, `--species` takes a common name, and
  the species warning prints as one line.
- JavaScript: the species warning is a `SpeciesIgnoredWarning` process warning
  in Node and a `console.warn` in the browser.
- JavaScript: `idSchema()` checks the source, `how`, `onError`, and `species`
  when the schema is built, so a typo throws at once. In `pattern` and `cache`
  mode its `validate` returns the result directly; in `remote` and `existence`
  mode it returns a Promise.
- JavaScript: the default cache folder on Windows is
  `%LOCALAPPDATA%\biobouncer\biobouncer\Cache`, the folder the Python package
  uses, so a snapshot that either package pulled is read by both. Snapshots in
  the old `%LOCALAPPDATA%\biobouncer\Cache` folder are not read.

### Fixed

- A Mutalyzer answer that it could not retrieve the reference sequence (error
  code `ERETR`) raises the remote error, or leaves the id indeterminate under
  `on_error = "indeterminate"`, and is never cached. It used to count as an
  invalid variant.
- Python: `Report.repair()` and `valid_id_mask()` keep a pandas index, so the
  result lines up when it is assigned back to a data frame.
- Python: a transport failure such as a truncated response becomes a
  `RemoteError`, so `on_error = "indeterminate"` catches it. The CLI exits `3`
  for it, and `2` with a one-line message for an unreadable input file.
- Python: threads that write the same cache file no longer collide.
- Python CLI: an input file with a byte order mark is read correctly, and output
  is UTF-8 whatever the console code page.
- R: an `on_error` that is not a single string raises
  `biobouncer_error_invalid_on_error`, and a failed cache write raises
  `biobouncer_error_write`.
- JavaScript: the remote cache keeps only the fields a check reads (one UniProt
  entry went from 849 KB to about 220 bytes). NCBI requests are spaced to three
  a second, and E-utilities requests carry `NCBI_API_KEY`.
  A custom transport that throws is retried and then reported as a
  `RemoteError`. `snapshots()` skips stray files in the cache folder. Fuzzy
  matching counts code points, as Python does.
- Speed: each snapshot is parsed once per process in Python and JavaScript, and
  each distinct input is checked once per call. In R, cache mode and fuzzy
  matching work on the whole column at once: 4,000 HGNC symbols take 0.02 s
  instead of 3 s, and 400 misspelled symbols take 0.9 s instead of 49 s.

### Added

- Every invalid result says why in a `reason` field, after `suggestion_kind` in
  result schema version 3. The codes are `wrong_prefix` (a CURIE of another
  source, such as `GO:0006915` checked against `mondo`), `malformed` (not the
  source's shape, including surrounding whitespace and anything a `format`
  suggestion fixes), `species_mismatch`, `not_current` (retired, obsolete,
  merged, secondary, withdrawn, an inactive UniProt entry, or an HGNC previous
  or alias symbol), and `not_found` (absent from the snapshot or the source).
  When several apply, the first in that list wins. `reason` is null for a
  valid, missing, or indeterminate value. The Python CLI prints it in the text,
  TSV, and JSON outputs, and JavaScript exports the `Reason` type (#129).
- JavaScript: `resultDict()` and `payload()` write the shared snake_case schema,
  so JSON from JavaScript matches R and Python.
- Python: `InvalidVersionError` is exported from the package.
- CURIE sources suggest their canonical id for the underscore form
  (`MONDO_0005148`), for an IRI under a base listed in the new `curie.iri_bases`
  (OBO PURLs, identifiers.org, EFO and ORDO bases, in http or https), and for a
  prefix listed in the new `curie.alt_prefixes`. Orphanet becomes a CURIE
  source, so `Orphanet:558`, `Orphanet_558`, and
  `http://www.orpha.net/ORDO/Orphanet_558` suggest `ORPHA:558`.
- New spec keys, checked by `tools/check_sources.py` and described in
  `CONTRIBUTING.md`: `curie.iri_bases`, `curie.alt_prefixes`, a `common` name in
  each species map entry, `base_id.strip`, and the HGVS `protein_one_letter`
  table.
- Python: `UnknownSpeciesError` and `SpeciesIgnoredWarning` are exported from
  the package.
- JavaScript: `pull()` downloads a full snapshot for cache mode and writes the
  same files as Python's `pull()`. In the browser build it throws
  `MissingDependencyError`.
- JavaScript: `BIOBOUNCER_REMOTE_WORKERS` sets how many remote lookups run at
  once, as in Python. The default is `1`, and results keep the input order.
- JavaScript: `UnknownSpeciesError` and `pull` are exported, with the
  `SuggestionKind`, `RepairOptions`, and `PullOptions` types.
- Python: `biobouncer.shiny.id_rule()` returns a `shiny_validate` rule for a
  Shiny for Python input, with the same message as the other adapters. It is
  the counterpart of R's `sv_biobouncer()` (#130).
- Documentation: Python use cases for cleaning a sample sheet, gating a pipeline
  step, and validating API input, and JavaScript guides for checking a CSV file
  in Node and validating form and request input.

### Security

- Development dependencies are updated for published advisories: the Python
  lockfile, and vitest 4 and esbuild 0.28 for JavaScript.
- The NCBI rate limit matches the NCBI domain and its subdomains only. It used
  to match any host name that ended in the same text.
- The npm release job runs in an `npm` environment, so protection rules set on
  that environment apply to every publish. The release tag reaches the version
  check through an environment variable.

## 0.2.0

### Changed

- Posit Software, PBC is added as a copyright holder in the LICENSE file.

### Notes

- A JavaScript package joins the R and Python packages in the same repository,
  with the same verdicts for the same input.
- 0.1.4 was released on CRAN only. This is the first PyPI release since 0.1.3,
  and it includes the 0.1.4 changes listed below.

### Fixed

- A gnomAD id with a `chr` prefix now gets a suggestion when an allele or the
  chromosome is lowercase, so `chr1-55516888-g-a` suggests `chr1-55516888-G-A`.
  An uppercase `CHR` prefix is suggested as `chr`. No verdict changes (#89).

## 0.1.4

### Added

- Two pattern sources for model-organism identifiers. `mgi` validates an MGI
  accession, such as `MGI:97306`, and `rgd` validates an RGD identifier, such
  as `RGD:3059`. Both require the prefix, since the bare number the registries
  record would accept any digits, and both repair a bare id or a lowercase
  prefix to the canonical form.

- Two pattern sources for genomic variant coordinates. `gnomad` validates a
  gnomAD-style `chrom-pos-ref-alt` string, such as `1-55516888-G-A`, with an
  optional `chr` prefix. `spdi` validates NCBI SPDI notation, such as
  `NC_000001.11:55516887:G:A`. Both check the coordinate shape offline in
  `pattern` mode, so an empty allele or a malformed field is rejected, not
  passed through as valid.

### Notes

- The release is timed by the R package, which is answering CRAN feedback on its
  first submission with documentation-only changes. The two packages share one
  version.

## 0.1.3

No functional change to the Python package. Released to keep the version aligned
with the R package's first CRAN submission.

## 0.1.2

### Fixed

- A lowercase gene symbol now suggests the right gene. `hgnc` suggestions in
  `cache` and `existence` mode ignore case, so `tp53` suggests `TP53` and `brca1`
  suggests `BRCA1`. Case previously spent the edit budget, which left a symbol
  either with no suggestion (`brca1` is four edits from `BRCA1`) or with the wrong
  one (`tp53` is two edits from both `TP53` and `CD53`, and the tie-break chose
  `CD53`). A lowercase typo resolves too: `tp52` suggests `TP53`, not
  `CD52`.

  A case-wrong symbol stays invalid and carries the approved spelling as a
  suggestion, so `report()` and `repair()` clean it while an adapter still flags
  the cell. Suggestions use the snapshot's own spelling, so `C9ORF72` and
  `c9orf72` both suggest `C9orf72`, not an uppercased form.

## 0.1.1

First release published to PyPI. `pip install biobouncer` now works. There is no
behavior change from 0.1.0 and the source list is unchanged.

### Fixed

- The source distribution no longer ships the built documentation site, the docs
  sources, or the example and theme directories. The sdist had no explicit file
  list, so those were picked up from the working tree; it drops from 1.6 MB to
  517 KB. The wheel was never affected.

### Notes

- A release now publishes to PyPI automatically, authenticated with Trusted
  Publishing instead of a stored API token. Before uploading, the release checks
  that the R and Python versions agree with the tag and that both artifacts carry
  the vendored spec under `_data/`.

## 0.1.0

First release.

### Security

- Remote mode no longer writes an `NCBI_API_KEY` (or contact email) into the
  on-disk response cache or into error messages; the credential is redacted from
  the request URL before it is stored or shown.
- Cache mode and `pull()` reject a snapshot `version` that contains a path
  separator or `..`, so a version label cannot read or write outside the snapshot
  directory.

### Added

- `check_id()` and `is_valid_id()` across 46 sources, with four modes: `pattern`
  (offline shape), `cache` (offline existence against a pinned snapshot), `remote`
  (live existence against a source API), and `existence` (snapshot first, then
  remote, degrading to `pattern` when a source has no resolver).
- Real `hgnc` gene-symbol validation in every mode: a bundled approved-symbol
  snapshot for offline `cache` checks, a genenames.org `remote` resolver, and a
  fuzzy "did you mean" suggestion for a near-miss symbol.
- `report()` and `Report.repair()` to validate and clean a whole column, with a
  `to_frame()` verdict table (pandas, polars, or pyarrow via narwhals).
- `synthesize()` builds a deterministic, labeled "messy column" for any source,
  matching the R `synthesize_ids()`.
- Per-id indeterminate state: `on_error="indeterminate"` leaves an unreachable id
  `valid=None` with the reason in a new `error` field, instead of failing the
  batch. Large remote columns can run concurrently via `BIOBOUNCER_REMOTE_WORKERS`.
- Species and version awareness, retired-identifier detection with a successor
  suggestion, and an `opentargets` GraphQL connector.
- Framework adapters: `checks.is_id` (pandera), `types.Id` (pydantic),
  `gx.ExpectColumnValuesToBeValidId` (Great Expectations), and
  `narwhals.valid_id_mask`. A missing cell is never treated as a failure.
- A `biobouncer` command-line tool that validates ids from arguments, a file, or
  standard input and exits non-zero on any invalid input.

### Notes

- R and Python return identical verdicts for the same input, enforced by a shared
  conformance corpus.
