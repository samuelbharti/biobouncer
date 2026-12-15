# Clean a column

Most input arrives as a whole column. `report` checks the column in one call. It
runs [`check_id`](reference.md#checking-identifiers) over every value and hands
back a `Report` you can turn into a data frame, count, or use to substitute the
fixable values.

`report` works with a plain list or with a pandas, polars, or pyarrow series. The
frame and the repaired column come back on the same backend you passed in.

## A quick pass over a column

```python
import biobouncer as bg

genes = ["TP53", "MLL", "notagene", None]
rep = bg.report(genes, "hgnc", how="cache")
rep
# <biobouncer report on 'hgnc' (cache mode): 1 valid, 1 repairable, 1 invalid, 1 missing of 4>
```

`MLL` is a previous symbol, so it is invalid but repairable: the approved
symbol is `KMT2A`. `notagene` is invalid with no fix. `None` is missing, not a failure.

## The verdict table

```python
rep.to_frame()
#       input  valid normalized suggestion suggestion_kind       reason error
# 0      TP53   True       TP53        NaN             NaN          NaN  None
# 1       MLL  False        NaN      KMT2A        replaced  not_current  None
# 2  notagene  False        NaN        NaN             NaN    not_found  None
# 3       NaN   None        NaN        NaN             NaN          NaN  None
```

`reason` says why a value failed. `MLL` is `not_current`: HGNC knows it, but as
a previous symbol. `notagene` is `not_found`: it has the shape of a symbol, but
no approved or previous symbol matches. The other codes are `wrong_prefix`,
`malformed`, and `species_mismatch`; the [guide](guide.md#reasons) lists them
all.

## Repair what you can

`repair` substitutes the invalid values whose suggestion is certain. Valid
values, unmappable values, and missing values are left as they were, so the
column keeps its length and order.

```python
rep.repair()
# ['TP53', 'KMT2A', 'notagene', None]
```

Whether a suggestion is certain depends on its `suggestion_kind`. `repair()`
applies `format` (the same id in its canonical form), `replaced` (the successor
of a retired id), and `alias` (the approved symbol for an HGNC alias). It leaves
`nearest` alone: that is the closest known id by edit distance, and for a gene
symbol it can be a different gene. Pass `fuzzy=True` to apply it as well.

```python
rep = bg.report(["TP53", "MLL", "ERBB1", "TP52", "tp53"], "hgnc", how="cache")
rep.to_frame()
#    input  valid normalized suggestion suggestion_kind       reason error
# 0   TP53   True       TP53        NaN             NaN          NaN  None
# 1    MLL  False        NaN      KMT2A        replaced  not_current  None
# 2  ERBB1  False        NaN       EGFR           alias  not_current  None
# 3   TP52  False        NaN       TP53         nearest    not_found  None
# 4   tp53  False        NaN       TP53          format    malformed  None

rep.repair()
# ['TP53', 'KMT2A', 'EGFR', 'TP52', 'TP53']
rep.repair(fuzzy=True)
# ['TP53', 'KMT2A', 'EGFR', 'TP53', 'TP53']
```

With a dataframe, repair the column in place:

```python
import pandas as pd

df = pd.DataFrame({"gene": ["TP53", "MLL", "notagene"]})
df["gene"] = bg.report(df["gene"], "hgnc", how="cache").repair()
```

## Counts without a data frame

`report` never requires a data-frame library for the verdicts themselves. Pass a
list and read `.results` (a list of `Result`) or `.summary` (the counts).
`repairable` counts the values `repair()` changes by default, so a `nearest`
suggestion is not counted:

```python
rep = bg.report(genes, "hgnc", how="cache")
rep.summary
# {'total': 4, 'valid': 1, 'invalid': 2, 'repairable': 1, 'missing': 1, 'indeterminate': 0}
```

`to_frame` and repairing a native series use narwhals; install it with
`pip install "biobouncer[narwhals]"`.

## Reports and adapters

`report` is for inspecting and cleaning. To *enforce* validity inside a
framework (pandera, Great Expectations, pydantic, shiny), use the
[adapters](guide.md) instead: they raise an error or flag the value, and return no table.
