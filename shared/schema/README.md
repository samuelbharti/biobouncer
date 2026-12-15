# Result schema

`result.json` is the single, language-neutral description of a serialized
`check_id` result. The R, Python, and JavaScript packages read it from their
vendored copies, so all three serialize a result the same way.

- `schema_version` labels the payload shape. Bump it when a field is added,
  removed, or renamed. Consumers read the version before the fields.
- `schema_version` 3 added `suggestion_kind` and `reason`.
- `result_fields` is the order of keys in one serialized result.
  `suggestion_kind` says what kind of correction `suggestion` is, and is null
  when `suggestion` is null:
  - `format`: the same id in its canonical form (case, padding, prefix,
    whitespace, a CURIE or IRI form, a one-letter HGVS protein change).
  - `replaced`: the successor of a retired, merged, obsolete, or secondary id,
    or of a previous HGNC symbol.
  - `alias`: the approved id that an HGNC alias symbol points to.
  - `nearest`: the closest known id by edit distance. It is a guess.

  When a correction takes more than one step, such as a case fix followed by a
  retired-id lookup, the kind is the kind of the last step that is not `format`.

  `reason` says why a value is invalid. Every result with `valid` false has
  one, and it is null when `valid` is true or null (a missing value, or an
  indeterminate one, which `error` explains). When several codes apply, the
  first in this list wins:
  - `wrong_prefix`: a CURIE whose prefix is neither the source's `prefix` nor
    one of its `alt_prefixes`, such as `GO:0006915` checked against `mondo`.
    Only a source with a `curie` block gives it. The prefix is read after a
    listed IRI base is removed; it is the text before the first `:` (or, inside
    such an IRI, the first `:` or `_`), starts with a letter, and holds only
    letters, digits, `.`, and `-`. The rest is not empty and does not start
    with `/`. When the rest starts with the source's own `prefix` or one of its
    `alt_prefixes`, followed by `:` or `_`, the value is this source's id in
    another namespace and is `malformed`: `obo:MONDO_0005148` checked against
    `mondo`.
  - `malformed`: not the source's shape. This includes surrounding whitespace,
    an empty value, and any value whose suggestion is `format`, such as `tp53`
    in HGNC cache mode.
  - `species_mismatch`: a well-formed id of another species than the one asked
    for.
  - `not_current`: known to the source but not a current id: retired,
    obsolete, withdrawn, merged, secondary, an inactive UniProt entry, or an
    HGNC previous or alias symbol, with or without a successor.
  - `not_found`: well formed, but absent from the snapshot (cache mode) or the
    source (remote mode). A `nearest` suggestion keeps this reason.

  Existence mode gives the reason of the mode that answered; `how` names it.

  `error` carries the reason a value could not be checked; it is set only for an
  indeterminate verdict (`valid` null with a non-null `error`), which a network
  failure under `on_error = "indeterminate"` produces.
- `summary_fields` is the set of counts a report summary reports. `repairable`
  is a subset of `invalid`: the invalid values whose suggestion is `format`,
  `replaced`, or `alias`, which `repair()` applies by default. A `nearest`
  suggestion is not counted. `total` is `valid + invalid + missing +
  indeterminate`.

This file is vendored into `pkg-r/inst/extdata/schema/`,
`pkg-py/src/biobouncer/_data/schema/`, and `pkg-js/src/_data/schema/` by
`tools/sync_shared.py`. Edit it here, never in a vendored copy.
