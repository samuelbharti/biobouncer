# Result schema

`result.json` is the single, language-neutral description of a serialized
`check_id` result. The R, Python, and JavaScript packages read it from their
vendored copies, so all three serialize a result the same way.

- `schema_version` labels the payload shape. Bump it when a field is added,
  removed, or renamed. Consumers read the version before the fields.
- `schema_version` 3 added `suggestion_kind`.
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
