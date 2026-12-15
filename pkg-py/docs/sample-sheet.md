# Clean a sample sheet

A sample sheet records what each sample is: the tissue it came from, the
disease of the donor, the cell type, a phenotype. When those columns hold
ontology terms, a typo or an outdated term breaks every join and every query
that relies on them, and nothing fails until the analysis gives an odd answer.
This page checks such a sheet in two passes. A shape pass runs offline and fixes
what it safely can. An existence pass asks the ontology itself which terms are
still current.

The sheet, `samples.csv`:

```text
sample_id,tissue,disease,cell_type,phenotype
S01,UBERON:0002107,MONDO:0005148,CL:0000182,HP:0000833
S02,uberon:2107,MONDO:0005148,CL:0000182,HP:0001250
S03,UBERON:0000955,mondo:4975,CL:0000540,hp:1250
S04,UBERON:0000955,MONDO:0004975,CL_0000540,HP:0000726
S05,UBERON:0002048,,CL:0000236,HP:0002090
S06,lung,MONDO:0004979,CL:0000236,HP:0002099
```

## Load the sheet

Read every column as text, so pandas does not turn an id into a number, and
index the rows by sample.

```python
import pandas as pd
import biobouncer as bg

df = pd.read_csv("samples.csv", dtype=str, index_col="sample_id")
```

Each id column maps to one source:

```python
columns = {
    "tissue": "uberon",
    "disease": "mondo",
    "cell_type": "cl",
    "phenotype": "hp",
}
```

## Check the shape offline

`report()` checks a whole column in one call. `pattern` mode needs no network
and no snapshot, so this pass is fast and gives the same answer every time.

```python
reports = {col: bg.report(df[col], src, how="pattern") for col, src in columns.items()}
for col, rep in reports.items():
    print(f"{col:<10} {rep.summary}")
```

```text
tissue     {'total': 6, 'valid': 4, 'invalid': 2, 'repairable': 1, 'missing': 0, 'indeterminate': 0}
disease    {'total': 6, 'valid': 4, 'invalid': 1, 'repairable': 1, 'missing': 1, 'indeterminate': 0}
cell_type  {'total': 6, 'valid': 5, 'invalid': 1, 'repairable': 1, 'missing': 0, 'indeterminate': 0}
phenotype  {'total': 6, 'valid': 5, 'invalid': 1, 'repairable': 1, 'missing': 0, 'indeterminate': 0}
```

`invalid` counts every value that failed, and `repairable` counts the ones among
them that `repair()` can fix. The empty disease cell of S05 is `missing`, not invalid.

## List the issues

Collect every failure, with its sample and column, into one table a person can
read:

```python
rows = []
for col, rep in reports.items():
    for sample, result in zip(df.index, rep.results):
        if result.valid is False:
            rows.append(
                {
                    "sample_id": sample,
                    "column": col,
                    "input": result.input,
                    "suggestion": result.suggestion,
                    "kind": result.suggestion_kind,
                    "reason": result.reason,
                }
            )
issues = pd.DataFrame(rows)
print(issues.to_string(index=False))
```

```text
sample_id    column       input     suggestion   kind    reason
      S02    tissue uberon:2107 UBERON:0002107 format malformed
      S06    tissue        lung            NaN    NaN malformed
      S03   disease  mondo:4975  MONDO:0004975 format malformed
      S04 cell_type  CL_0000540     CL:0000540 format malformed
      S03 phenotype     hp:1250     HP:0001250 format malformed
```

Three values have a lowercase prefix and missing zero padding, and `CL_0000540`
uses the underscore form of the CURIE. Their fix is certain, so the suggestion
is the canonical form and its kind is `format`. One has no fix: `lung` is a
free-text label, not a term, so it needs a person. All five are `malformed`:
the shape pass judges only the shape. A term that has the right shape but is
retired shows up in the existence pass below.

## Repair what has a fix

`repair()` replaces each value whose suggestion is `format`, `replaced`, or
`alias` and leaves the rest as they were. A `nearest` suggestion, a guess by
edit distance, is applied only with `repair(fuzzy=True)`. The repaired column
keeps the column's index, so the result lines up with the sheet.

```python
for col, rep in reports.items():
    df[col] = rep.repair()
print(df)
```

```text
                   tissue        disease   cell_type   phenotype
sample_id
S01        UBERON:0002107  MONDO:0005148  CL:0000182  HP:0000833
S02        UBERON:0002107  MONDO:0005148  CL:0000182  HP:0001250
S03        UBERON:0000955  MONDO:0004975  CL:0000540  HP:0001250
S04        UBERON:0000955  MONDO:0004975  CL:0000540  HP:0000726
S05        UBERON:0002048            NaN  CL:0000236  HP:0002090
S06                  lung  MONDO:0004979  CL:0000236  HP:0002099
```

## Check that each term still exists

A well-formed id can still name a term the ontology has retired. `remote` mode
asks the Ontology Lookup Service about each distinct term. Only the terms that
passed the shape check are sent, and with `on_error="indeterminate"` a failed
request leaves that term unresolved and lets the rest finish.

```python
for col, src in columns.items():
    terms = [t for t in df[col].dropna().unique() if bg.is_valid_id(t, src)]
    results = bg.check_id(terms, src, how="remote", on_error="indeterminate")
    replacements = {r.input: r.suggestion for r in results if r.suggestion}
    for r in results:
        if r.valid is not True:
            print(f"{col:<10} {r.input}  valid={r.valid}  suggestion={r.suggestion}  checked={r.version}")
    df[col] = df[col].replace(replacements)
```

```text
phenotype  HP:0000833  valid=False  suggestion=HP:0001952  checked=2026-12-15T07:21:51Z
```

HP marks `HP:0000833` as obsolete and names `HP:0001952` as its replacement, so
the replacement comes from the ontology's own record (its kind is `replaced`)
and is applied. `version`
holds the time of the lookup, since a live answer can change. Each answer is
cached on disk, so a second run does not ask OLS again.

## Write the results

```python
issues.to_csv("samples.issues.csv", index=False)
df.to_csv("samples.clean.csv")
```

`samples.clean.csv`:

```text
sample_id,tissue,disease,cell_type,phenotype
S01,UBERON:0002107,MONDO:0005148,CL:0000182,HP:0001952
S02,UBERON:0002107,MONDO:0005148,CL:0000182,HP:0001250
S03,UBERON:0000955,MONDO:0004975,CL:0000540,HP:0001250
S04,UBERON:0000955,MONDO:0004975,CL:0000540,HP:0000726
S05,UBERON:0002048,,CL:0000236,HP:0002090
S06,lung,MONDO:0004979,CL:0000236,HP:0002099
```

The clean sheet still holds `lung`, and `samples.issues.csv` lists it for
whoever owns the sheet. Run the same script again after it is
fixed. When every column reports no invalid values, the sheet is ready.
