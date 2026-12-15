# Command line

Installing the Python package puts a `biobouncer` command on your path. It
validates identifiers from arguments, files, or standard input, and exits
non-zero when any input is invalid, so it drops straight into shell pipelines
and CI checks.

```bash
pip install biobouncer
biobouncer --version
```

## Check identifiers

```console
$ biobouncer check --source mondo MONDO:0005148 mondo:5148 GO:0006915
ok    MONDO:0005148
FAIL  mondo:5148  malformed; did you mean MONDO:0005148? (format)
FAIL  GO:0006915  wrong_prefix
```

A failed id is followed by its reason: `wrong_prefix` (a CURIE of another
source), `malformed` (not the source's shape), `species_mismatch`,
`not_current` (retired, obsolete, or a previous symbol), or `not_found` (absent
from the snapshot or the source). The word in brackets is the suggestion's kind:
`format` (the same id in its canonical form), `replaced` (the successor of a
retired id), `alias` (the approved symbol for an HGNC alias), or `nearest` (an
edit-distance guess, which may be a different id).

The exit code is `0` when every input is valid, `1` when any input is invalid,
`2` on a usage error such as an unknown source or an input file that cannot be
read, and `3` when a remote check cannot reach the source API or cannot read its
answer. A remote id that cannot be checked does not sink the whole run: it
prints as `ERR` with the error message, the ids that could be checked still print their
verdicts, and the run exits `3`. That makes it usable as a gate:

```bash
biobouncer check --source mondo --file ids.txt || echo "some ids are invalid"
```

Read from a file (one id per line, blank lines ignored) or from a pipe:

```bash
biobouncer check --source mondo --file ids.txt
cat ids.txt | biobouncer check --source mondo
```

Pick the checking mode and, where it applies, a species or version:

```bash
biobouncer check --source ensembl --how remote --species homo_sapiens ENSG00000139618
```

`--species` takes the species name, its common name (`human`), or an NCBI taxon
id (`9606`). An unknown species is a usage error that lists the accepted values,
and the run exits `2`. A species given for a source that does not check species
is ignored with a warning on standard error:

```console
$ biobouncer check --source mondo --species human MONDO:0005148
biobouncer check: warning: The species argument is ignored for 'mondo', which does not check species.
ok    MONDO:0005148
```

In `cache` mode with no `--version`, the check reads the source's pinned
snapshot or the newest one `biobouncer pull` downloaded. It never falls back to
the small bundled sample; pass `--version sample` to check against that.

Remote checks cache each answer. Add `--refresh` to skip the cache and look the
id up live again.

## Output formats

`--format text` (the default) is human-readable. `--format tsv` and
`--format json` are for scripts. When an input fails, every format also writes a
summary line such as `2 of 3 invalid for mondo (pattern mode)` to standard
error, so the verdicts on standard output stay clean. Add `--quiet` to drop it,
and `--invalid-only` to print only the failures.

```console
$ biobouncer check --source uniprot --format tsv -q P04637 p04637
input   valid   normalized      suggestion      suggestion_kind reason  error
P04637  true    P04637
p04637  false           P04637  format  malformed
```

The `error` column and, in the JSON output, an `indeterminate` count carry the
ids a remote check could not reach.

The JSON output is a versioned envelope: a `schema_version`, a `summary` with the
counts over the whole batch, and a `results` list with one object per id carrying
every field, including `reason`, `version`, and `species`.

```bash
biobouncer check --source mondo --format json mondo:5148 | jq '.results[0].suggestion'
# "MONDO:0005148"
```

## Discover sources

`biobouncer sources` lists the keys, and `biobouncer info` shows a valid example and
the supported modes for each.

```console
$ biobouncer info --source mondo
key     name                    example         modes                   species_aware
mondo   MONDO Disease Ontology  MONDO:0005148   pattern,cache,remote    false
```

See the [sources cookbook](sources.md) for the full list.

## Cache snapshots

Cache mode checks an id against a pinned local snapshot. `biobouncer snapshots`
lists the snapshots you have, both the ones bundled with the package (a small
sample per ontology and the full HGNC set) and any you have downloaded, and
prints the cache directory where downloads go.

```console
$ biobouncer snapshots
cache dir: /home/you/.cache/biobouncer
source  version     n_ids  location
bto     sample      7      bundled
chebi   sample      5      bundled
cl      sample      7      bundled
doid    sample      7      bundled
efo     sample      5      bundled
go      sample      6      bundled
hgnc    2026-07-07  45019  bundled
hgnc    sample      7      bundled
hp      sample      7      bundled
mondo   sample      6      bundled
mp      sample      7      bundled
pato    sample      7      bundled
so      sample      7      bundled
uberon  sample      7      bundled
```

`biobouncer pull --source mondo` downloads a full snapshot for a source that has a
builder (the OBO ontologies, or `hgnc` via its complete-set TSV) and writes it to
the cache directory. A source with no builder, such as `ensembl`, exits `2`.
