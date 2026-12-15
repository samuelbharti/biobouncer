# shared/fixtures

Test fixtures shared by the R, Python, and JavaScript test suites.

## Remote fixtures

Recorded responses for `remote` mode so the default test suite stays offline.

Layout: `remote/<resolver>/<subkey>/<id>.json`, where the id has its colon
replaced by an underscore. The subkey groups ids within a resolver:

- `ols`: the ontology, for example `remote/ols/mondo/MONDO_0005148.json`.
- `ensembl`: the constant `id`, for example `remote/ensembl/id/ENSG00000139618.json`.
- `uniprot`: the constant `uniprotkb`, for example `remote/uniprot/uniprotkb/P01308.json`.

Each file is a distilled transport response. Only `status` and `body` are read;
`url` and `recorded` record where and when the response came from.

```json
{"resolver": "ols", "url": "...", "recorded": "2026-07-09",
 "status": 200, "body": {"page": {"totalElements": 1}}}
```

Existence is decided per resolver:

- `ols`: present is `status` 200 with `body.page.totalElements` at least 1;
  absent is `status` 404. A present term that is obsolete has
  `body._embedded.terms[0].is_obsolete` true, and its successor (when any) is in
  `term_replaced_by` as a short form or a full IRI; such a term is invalid with
  the successor as its suggestion.
- `ensembl`: present is `status` 200; absent is `status` 400. The body is not read.
- `uniprot`: a present entry is `status` 200 with `body.entryType` starting with
  `UniProtKB`; a retired entry is `status` 200 with `entryType` `Inactive`. A
  `status` 404 is treated as absent. `body.organism.taxonId` is used for the
  remote species check. When `body.primaryAccession` differs from the requested
  accession, the request named a secondary accession: it is invalid and the
  primary accession is its suggestion.
- `genenames`: present is `status` 200 with `body.response.numFound` at least 1
  and an `Approved` first doc. The service matches symbols without case, so when
  the doc's `symbol` differs from the requested id, the id is invalid and the
  approved `symbol` is its suggestion.
- `mutalyzer`: present is `status` 200; absent is `status` 422 (a wrong reference
  base or residue, a coordinate out of range). A 422 whose `body.custom.errors`
  holds an error with `code` `ERETR` means Mutalyzer could not retrieve the
  reference sequence. That gives no answer: it raises the remote error, or leaves
  the id indeterminate under `on_error = "indeterminate"`, and it is never
  cached. A one-letter protein description is looked up in its three-letter
  form, so its fixture is named and addressed by that form.
- `dbsnp`: a `status` 200 body carries one of `primary_snapshot_data` (current),
  `merged_snapshot_data` (merged; `merged_into` names the current rsID, which is
  suggested), or `withdrawn_snapshot_data` (withdrawn, no successor). Absent is
  `status` 404.

A `status` 200 response that does not carry the field its resolver reads, such as
an HTML outage page that parses to `null`, gives no answer. It raises the remote
error, or leaves the id indeterminate under `on_error = "indeterminate"`, and it
is never cached.

Fixtures are distilled to the keys the verdict reads. A fixture whose `recorded`
field is `synthetic` stands for a response a live API returns only during an
outage; the corpus cases that use one are marked `offline_only`.

When a `species` is requested, remote mode also checks it: Ensembl from the id
prefix (offline), UniProt from the entry's organism taxon id.

A versioned Ensembl id (`ENSG00000139618.15`) or a UniProt isoform (`P04637-2`)
is looked up by its base id, so it reads the base id's fixture.

All three packages load these through the same transport seam they use for live
requests, so a fixture exercises the real existence logic. Live requests are
opt-in through the `BIOBOUNCER_REMOTE_TESTS` environment variable.

## Column fixtures

`columns/<source>.cases.jsonl` holds a synthetic messy column for each source,
checked in `pattern` mode, with each row labeled valid, repairable, invalid, or
missing. A source that ships a snapshot also has `columns/<source>.cache.jsonl`,
checked in `cache` mode against the `sample` snapshot. `python tools/gen_columns.py`
writes these files. The column tests feed each column through the report
function, and the synthetic-generator tests check that the generator reproduces
it.
