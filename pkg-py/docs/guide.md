# Guide

This guide covers the checking modes, suggestions and their kinds, the input
forms biobouncer repairs, species and version awareness, HGVS syntax, and the
validation framework adapters. Every example runs offline except the remote
ones, which are shown without running.

## The checking modes

`how` selects how strict and how online the check is.

| Mode        | Checks                                            | Network |
| ----------- | ------------------------------------------------- | :-----: |
| `pattern`   | Is the string well-formed for this source?        |   no    |
| `cache`     | Does the id exist in a pinned local snapshot?     |   no    |
| `remote`    | Does the id exist right now in the source?        |   yes   |
| `existence` | Snapshot if one answers, else remote, else pattern. | maybe   |

### pattern

The default. Offline shape check, no reference data.

```python
import biobouncer as bg

bg.is_valid_id("MONDO:0005148", source_db="mondo", how="pattern")
# True
```

### cache

`cache` mode checks existence against a pinned, offline snapshot. A small
`sample` snapshot ships with the package for each snapshot source, so the
example below needs no download. A real analysis pins a dated snapshot instead.

```python
for r in bg.check_id(
    ["MONDO:0005148", "MONDO:9999999"],
    source_db="mondo",
    how="cache",
    version="sample",
):
    print(r.input, r.valid)
# MONDO:0005148 True
# MONDO:9999999 False
```

`MONDO:9999999` is well-formed, so it passes `pattern`, but it is not in the
snapshot, so it fails `cache`. Snapshots are managed with `pull`, `snapshots`,
and `cache_dir`.

With no `version`, `cache` mode reads the source's pinned snapshot (HGNC ships
one, `2026-07-07`) or else the newest snapshot `pull` downloaded. It never falls
back to the sample, since a check against a few ids would fail almost every real
input. With nothing installed it raises `MissingSnapshotError`:

```text
MissingSnapshotError: No snapshot of 'mondo' is installed. Run pull('mondo') to download one, or pass version='sample' to use the small bundled sample.
```

### remote

`remote` mode checks existence live against a source API. It needs a network, so
it is not run here, but the call looks like this:

```python
bg.check_id("ENSG00000139618", source_db="ensembl", how="remote")
```

A network failure in `remote` mode raises `RemoteError`. So does an answer that
lacks the field the verdict reads, such as an outage page sent with status 200,
and that answer is never cached. A failed lookup never returns a silent `False`,
so it cannot be mistaken for an absent identifier. Every cache and remote result
records the snapshot version or the time of the lookup.

Some inputs still resolve at the source but are not the current id, and
`remote` mode marks them invalid. An approved HGNC symbol written in the wrong
case gets the approved symbol as a `format` suggestion. A UniProt secondary
accession, a merged dbSNP rsID, and an obsolete ontology term get the current id
as a `replaced` suggestion. A withdrawn rsID has no successor, so it gets no
suggestion. A malformed input whose repaired form turns out to be retired gets
the successor too: `GO_0006917` suggests `GO:0006915`, the term that replaced
the obsolete `GO:0006917`.

Pass `on_error="indeterminate"` to keep going when one id is unreachable: that id
comes back `valid=None` with the failure message in its `error` field, and the
rest of the column is still checked.

```python
bg.check_id(genes, source_db="hgnc", how="remote", on_error="indeterminate")
```

Checking a large column live is faster with several requests in flight. Set
`BIOBOUNCER_REMOTE_WORKERS` to the number of concurrent lookups (the default is `1`,
sequential). Concurrency never changes a verdict, only the order the network is
touched, and per-host politeness still applies: requests to NCBI hosts are held
to three a second. With `NCBI_API_KEY` set, E-utilities requests carry the key
and go at ten a second. Requests to other NCBI services, such as the dbSNP API,
do not carry the key and stay at three.

### existence

`existence` picks the strongest check available for the source. A named
`version` reads that snapshot and raises `MissingSnapshotError` when it is not
installed. With no `version`, it reads the source's default snapshot (the same
one `cache` mode reads), else asks the source API when the source has a
resolver, else checks the pattern. Each result's `how` names the mode that
answered:

```python
bg.check_id("TP53", source_db="hgnc", how="existence")[0].how
# 'cache'  (HGNC ships a pinned snapshot)
bg.check_id("COSM476", source_db="cosmic", how="existence")[0].how
# 'pattern'  (COSMIC has no snapshot and no resolver)
```

## Suggestions and their kinds

An invalid input that biobouncer can map to a valid id gets a `suggestion`, and
`suggestion_kind` says what the suggestion is:

| Kind       | Meaning                                                        |
| ---------- | -------------------------------------------------------------- |
| `format`   | The same id in its canonical form.                             |
| `replaced` | The successor of a retired, merged, or obsolete id.            |
| `alias`    | The approved HGNC symbol that an alias symbol points to.       |
| `nearest`  | The closest known id by edit distance. It is a guess.          |

```python
for r in bg.check_id(["ERBB1", "MLL", "tp53", "TP52"], source_db="hgnc", how="cache"):
    print(r.input, r.suggestion, r.suggestion_kind)
# ERBB1 EGFR alias
# MLL KMT2A replaced
# tp53 TP53 format
# TP52 TP53 nearest
```

`TP52` is not a gene, and `TP53` is only the closest approved symbol. The nearest
symbol to a typo can be a different gene, so `Report.repair()` applies `format`,
`replaced`, and `alias` suggestions and leaves a `nearest` one for a person to
check (pass `fuzzy=True` to apply it as well). When a suggestion takes two steps,
such as a case fix and then a retired-id lookup, its kind is the kind of the
step that is not `format`.

## Reasons

Every invalid result carries a `reason`, one of five codes. A valid result, a
missing input, and an indeterminate remote check have `reason=None`.

| Reason             | Meaning                                                                         |
| ------------------ | ------------------------------------------------------------------------------- |
| `wrong_prefix`     | A CURIE with another source's prefix, such as `GO:0006915` for `mondo`.         |
| `malformed`        | Not the source's shape, including whitespace and anything a `format` suggestion fixes. |
| `species_mismatch` | A well-formed id of another species than the one asked for.                    |
| `not_current`      | Known to the source but retired, obsolete, merged, secondary, withdrawn, or a previous or alias symbol. |
| `not_found`        | Well formed, but not in the snapshot or not at the source.                     |

Only a source with a CURIE prefix, such as `mondo`, `go`, or `mgi`, gives
`wrong_prefix`. Pattern mode gives the first three codes. Cache mode gives every
code except `species_mismatch`, since it takes no species, and remote mode can
give all five. Existence mode gives the reason of the mode that answered.

```python
bg.check_id("GO:0006915", source_db="mondo")[0].reason
# 'wrong_prefix'
bg.check_id("ENSMUSG00000059552", source_db="ensembl", species="human")[0].reason
# 'species_mismatch'
for r in bg.check_id(["tp53", "MLL", "TP52", "NOTAGENE"], source_db="hgnc", how="cache"):
    print(r.input, r.suggestion, r.reason)
# tp53 TP53 malformed
# MLL KMT2A not_current
# TP52 TP53 not_found
# NOTAGENE None not_found
```

`tp53` differs from `TP53` only by case, which a `format` suggestion fixes, so
it is `malformed`. `TP52` keeps `not_found`: its suggestion is a `nearest`
guess. When more than one code applies, the first in the table wins, so
`" GO:0006915 "` in a `mondo` column is `wrong_prefix`, not `malformed`, and a
mouse id written in lowercase and checked as human is `malformed`.

## Input forms

Each of these inputs fails the check as written and gets the canonical id as a
`format` suggestion:

- Leading or trailing whitespace, including a no-break space (U+00A0) and a
  byte order mark (U+FEFF). A value that is only whitespace is invalid with no
  suggestion, the same as an empty string.
- A CURIE in the wrong case or without padding (`mondo:5148`).
- The underscore form of a CURIE (`MONDO_0005148`).
- An OBO PURL or identifiers.org IRI, in http or https
  (`https://purl.obolibrary.org/obo/MONDO_0005148`).
- An alternative prefix (`Orphanet:558` for `ORPHA:558`).

```python
for r in bg.check_id(
    [" MONDO:0005148\u00a0", "MONDO_0005148", "https://purl.obolibrary.org/obo/MONDO_0005148"],
    source_db="mondo",
):
    print(repr(r.input), r.suggestion, r.suggestion_kind)
# ' MONDO:0005148\xa0' MONDO:0005148 format
# 'MONDO_0005148' MONDO:0005148 format
# 'https://purl.obolibrary.org/obo/MONDO_0005148' MONDO:0005148 format
```

A versioned Ensembl id (`ENSG00000139618.15`) and a UniProt isoform
(`P04637-2`) are valid as written. Cache and remote modes look up the base id
(`ENSG00000139618`, `P04637`), and the species check reads it too.

## Species and version awareness

Some sources are species-aware. For Ensembl the species is encoded in the id, so
`pattern` mode can reject a well-formed id that belongs to the wrong species.

```python
# ENSMUSG is a mouse gene id.
bg.is_valid_id("ENSMUSG00000059552", source_db="ensembl", species="mus_musculus")
# True
bg.is_valid_id("ENSMUSG00000059552", source_db="ensembl", species="homo_sapiens")
# False
```

`species` accepts the species name (`"homo_sapiens"`), its common name
(`"human"`), or an NCBI taxon id (`9606` or `"9606"`), in any case. The result's
`species` is the canonical name. A value the source does not list raises
`UnknownSpeciesError`, which names what the source accepts:

```text
UnknownSpeciesError: Unknown species 'platypus' for 'ensembl'. Use one of: homo_sapiens (human, taxon 9606), mus_musculus (mouse, taxon 10090), rattus_norvegicus (rat, taxon 10116), danio_rerio (zebrafish, taxon 7955), gallus_gallus (chicken, taxon 9031), bos_taurus (cow, taxon 9913), sus_scrofa (pig, taxon 9823), canis_lupus_familiaris (dog, taxon 9615).
```

A source that is not species-aware does not check species. It ignores the
argument, sets the result's `species` to `None`, and warns
`SpeciesIgnoredWarning` once per call.

## HGVS variant syntax

The `hgvs` source checks the syntax of an HGVS sequence variant name. This is a
grammar check in `pattern` mode. It confirms the shape of the variant. It does
not check coordinates or that the variant exists.

```python
bg.is_valid_id(
    [
        "NM_004006.2:c.4375C>T",
        "NP_003997.1:p.(Gly56Ala)",
        "NM_004006.2:c.76insG",
    ],
    source_db="hgvs",
)
# [True, True, False]
```

The last one is invalid: an insertion sits between two flanking positions,
so it needs a range such as `c.76_77insG`.

A protein change written with one-letter amino acid codes is valid, and
`normalized` gives the three-letter form. `*` becomes `Ter`.

```python
for r in bg.check_id(["NP_000537.3:p.R175H", "NP_003997.1:p.(W26*)"], source_db="hgvs"):
    print(r.input, r.normalized)
# NP_000537.3:p.R175H NP_000537.3:p.Arg175His
# NP_003997.1:p.(W26*) NP_003997.1:p.(Trp26Ter)
```

`remote` mode looks a variant up against the Mutalyzer normalizer, which goes
beyond the offline syntax check. A one-letter protein change is looked up in its
three-letter form. When Mutalyzer cannot retrieve the reference sequence (error
code `ERETR`), there is no answer: the check raises `RemoteError`, or leaves the
id indeterminate under `on_error="indeterminate"`.

## Framework adapters

The adapters call the same checks as `check_id`, so they return the same
verdicts. Install the pandera and pydantic adapters with
`pip install "biobouncer[adapters]"`. The Shiny rule needs no extra.

### pandera

`biobouncer.checks.is_id` returns a pandera `Check` for a column of identifiers.

```python
import pandas as pd
import pandera.pandas as pa
from biobouncer.checks import is_id

schema = pa.DataFrameSchema(
    {
        "disease_id": pa.Column(str, is_id(source_db="mondo")),
        "target_id": pa.Column(str, is_id(source_db="ensembl", species="homo_sapiens")),
    }
)

df = pd.DataFrame(
    {"disease_id": ["MONDO:0005148"], "target_id": ["ENSG00000141510"]}
)
schema.validate(df)
```

A failing column raises `SchemaError`, whose message names each failing value
and its suggestion: `'mondo:5148' is not a valid mondo id; did you mean
MONDO:0005148?`. The check takes the arguments of `check_id`, including
`on_error` and `refresh`. Under `on_error="indeterminate"`, a value whose remote
check could not complete fails the check.

### pydantic

`biobouncer.types.Id` returns a validating string type. Use it as a field
annotation, most readably through an alias.

```python
from pydantic import BaseModel
from biobouncer.types import Id

MondoId = Id("mondo")


class Association(BaseModel):
    disease: MondoId


Association(disease="MONDO:0005148")
```

A value that is not valid for the source raises a pydantic `ValidationError`
whose message names the suggestion: `'mondo:5148' is not a valid mondo id; did
you mean MONDO:0005148?`. `Id` takes `on_error` and `refresh` as well. Under
`on_error="indeterminate"`, a value whose remote check could not complete fails
with `'X' could not be checked against mondo: <error>`.

### Shiny

`biobouncer.shiny.id_rule` returns a validation rule for an input in a Shiny for
Python app. The rule is a plain function for the `add_rule()` method of
[shiny_validate](https://github.com/posit-dev/py-shiny-validate), the Python port
of shinyvalidate, so biobouncer itself does not depend on Shiny.

```python
from shiny import App, render, req, ui
from shiny_validate import InputValidator, check

from biobouncer.shiny import id_rule

app_ui = ui.page_fluid(
    ui.input_text("disease", "MONDO id"),
    ui.output_text("chosen"),
)


def server(input, output, session):
    iv = InputValidator()
    iv.add_rule("disease", check.required())
    iv.add_rule("disease", id_rule("mondo"))
    iv.enable()

    @render.text
    def chosen():
        req(iv.is_valid())
        return f"Disease: {input.disease()}"


app = App(app_ui, server)
```

The rule returns `None` for a valid id. For an invalid one it returns the
message that shiny_validate displays: `'mondo:5148' is not a valid mondo id; did
you mean MONDO:0005148?`, or the fixed text passed as `message`. An empty input
(`None` or `""`) passes the rule, which leaves `check.required()` to decide
whether a value is needed. A value of only spaces fails, since
`check.required()` counts it as filled in. A multiple-choice input gives a
tuple, and the rule checks each value in it, skips empty ones, and names the
first that fails.

`id_rule` takes `on_error` and `refresh` as well. Under
`on_error="indeterminate"`, a value whose remote check could not complete fails
with `'X' could not be checked against mondo: <reason>`. Under the default
`"raise"`, the rule raises the remote error, and shiny_validate shows its text
as an unexpected error.

## Generating test data

`synthesize` builds a labeled "messy column" for any source, so you can exercise a
validation pipeline without hand-writing test ids:

```python
import biobouncer as bg

rows = bg.synthesize("mondo")
# each row has input, category (valid/repairable/invalid/missing), and the
# pattern-mode valid/normalized/suggestion/suggestion_kind/reason for that input
column = [row["input"] for row in rows]
bg.report(column, "mondo").summary
```

The column is deterministic and offline, and the R `synthesize_ids()` and the
JavaScript `synthesize()` produce the same one. `ec`, `hgvs`, and `hgnc` have no
repairable form, so they omit that category. Pass `how="cache"` for a
snapshot-mode column, where a repairable value can be a retired id that maps to
its successor. A value whose only suggestion is `nearest` is categorized as
invalid, since `repair()` does not apply it by default. Any other mode raises a
`ValueError`, so `synthesize` never reaches the network.
