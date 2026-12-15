# shared/corpus

Cross-language conformance cases. The R, Python, and JavaScript test suites load
these cases and assert the same verdicts, which is how the three implementations
are kept in agreement.

- `<source>.cases.jsonl` holds the offline cases for one source: `pattern`,
  `cache`, and `existence` modes. They run in every default test suite.
- `remote/<source>.jsonl` holds the `remote` cases, plus `existence` cases that
  go to the network. The default suites run them against the recorded responses
  in `shared/fixtures/remote/` (see `shared/fixtures/README.md`). A live run is
  opt-in through `BIOBOUNCER_REMOTE_TESTS`.

## Case format

One JSON object per line:

```json
{"input": "MLL", "source_db": "hgnc", "how": "cache", "version": "sample",
 "expect": {"valid": false, "suggestion": "KMT2A", "suggestion_kind": "replaced",
            "reason": "not_current"},
 "note": "a previous symbol suggests its approved successor"}
```

Top-level keys:

| Key | Meaning |
| --- | --- |
| `input` | The value passed to `check_id`. |
| `source_db` | The source key. |
| `how` | `pattern`, `cache`, `remote`, or `existence`. |
| `version` | Optional snapshot version, most often `sample`, the small bundled snapshot. A cache case without one tests the default version. |
| `species` | Optional species: a name, a common name, a taxon as a number, or a taxon as a string of digits. |
| `on_error` | Optional, remote cases only: `raise` (the default) or `indeterminate`. |
| `offline_only` | Optional, remote cases only: `true` when the case reads a synthetic fixture, so the live run skips it. |
| `note` | Plain text for the reader. Never compared. |

Keys of `expect`:

| Key | Meaning |
| --- | --- |
| `valid` | `true`, `false`, or `null` for an indeterminate verdict. Required unless `raises` is given. |
| `normalized` | The canonical form. Absent means null. |
| `suggestion` | The proposed correction. Absent means null. |
| `suggestion_kind` | `format`, `replaced`, `alias`, or `nearest`. Absent means null. Every case with a suggestion carries one. |
| `reason` | `wrong_prefix`, `malformed`, `species_mismatch`, `not_current`, or `not_found` (see `shared/schema/README.md`). Absent means null. Every case with `valid` false carries one. |
| `error` | `true` when the result carries an error (an indeterminate remote verdict). |
| `how` | When present, the mode that answered, compared with the result's `how`. An `existence` case uses it to say which mode it fell to. |
| `species` | When present, compared with the result's canonical species name. |
| `version` | When present, compared with the result's version. |
| `raises` | The call raises in place of returning a result. One of `unknown_species`, `missing_snapshot`, or `remote_error`. |
| `warning` | The call warns exactly once. One of `species_ignored`. |

Each package maps the names in `raises` and `warning` to its own classes. In
Python these are `UnknownSpeciesError`, `MissingSnapshotError`, `RemoteError`,
and `SpeciesIgnoredWarning`.

The runners give each case an empty cache directory, so a case sees only the
snapshots bundled with the package.

## Coverage rule

A new source is not done until it has cases for a valid id, an invalid id, a
wrong-case id, a wrong species (when the source checks species), a retired id
(when the source has a successor map), and a CURIE of another source (when the
source has a `curie` block).
