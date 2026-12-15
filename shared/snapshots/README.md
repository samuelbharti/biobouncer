# shared/snapshots

Pinned snapshots of valid identifiers for `cache` mode. Each snapshot is a plain
text file of canonical identifiers, one per line, at
`snapshots/<source>/<version>.txt`, or gzip-compressed at
`snapshots/<source>/<version>.txt.gz`.

The `sample` version bundled here is a small, curated subset of real identifiers.
It ships with the packages so that `cache` mode works offline and the tests are
deterministic. It is not the full identifier set for any source.

`hgnc` also has a full snapshot here, named by its HGNC release date
(`2026-07-07`), and its spec pins that version as the default. Other full
snapshots are produced by `biobouncer_pull()` (R) or `biobouncer.pull()` (Python)
and are written to the user cache directory, not committed here. `cache` mode
looks in the user cache directory first and falls back to a bundled snapshot.
With no version given, `cache` mode uses the source's pinned `default_version`,
else the newest installed snapshot that is not `sample`. The `sample` is used
only when `version = "sample"` is passed.

An optional sidecar `snapshots/<source>/<version>.retired.tsv` (or
`.retired.tsv.gz`) maps a retired identifier to its successor, one
`retired<TAB>successor` pair per line (the successor may be empty). In `cache` mode a well-formed id that is not in the
snapshot but is in this map is invalid, with the successor as its suggestion.

A line may carry a third field that names the suggestion kind. `alias` marks an
alias symbol that maps to one approved symbol (HGNC `alias_symbol`), and the
suggestion kind is `alias`. A line with no third field is a retired or merged id
(an OBO `replaced_by` or `alt_id`, an HGNC previous symbol), and the suggestion
kind is `replaced`. The builders write the third field only for aliases.

These files are vendored into each package by `python tools/sync_shared.py`. Do
not edit the vendored copies by hand.
