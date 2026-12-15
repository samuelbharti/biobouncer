# biobouncer

biobouncer checks gene symbols, ontology terms, variant formats, and database
identifiers, and gives the same answer for the same input in Python, R, and
JavaScript. The [R](https://www.samuelbharti.com/biobouncer/r/) and
[JavaScript](https://www.samuelbharti.com/biobouncer/js/) packages have their
own documentation sites.

## Install

```bash
pip install biobouncer

# development version from the monorepo subdirectory
pip install "git+https://github.com/samuelbharti/biobouncer.git#subdirectory=pkg-py"
```

The framework adapters (pandera, pydantic) are an optional extra, as are the
Great Expectations and narwhals adapters:

```bash
pip install "biobouncer[adapters]"   # pandera, pydantic
pip install "biobouncer[gx]"         # Great Expectations
pip install "biobouncer[narwhals]"   # narwhals (pandas, polars, pyarrow)
```

## A first check

`pattern` mode is offline and deterministic. It checks the shape of an
identifier against the source's pattern. It does not check that the identifier
exists.

```python
import biobouncer as bg

bg.is_valid_id("MONDO:0005148", source_db="mondo")
# True

bg.is_valid_id(["P04637", "p04637"], source_db="uniprot")
# [True, False]
```

`is_valid_id` returns a single `bool` for a scalar input and a `list[bool]` for
a list. It preserves the order and length of the input.

## Rich results

`check_id` returns a list of `Result` records, one per input, in the same order.
Each record has the `valid` field (`True`, `False`, or `None`), the canonical
form of a valid input, a best-effort correction for an invalid but mappable one
with the kind of correction it is, and the reason an invalid input failed.

```python
for r in bg.check_id(["MONDO:0005148", "mondo:5148", "GO:0006915"], source_db="mondo"):
    print(r.input, r.valid, r.normalized, r.suggestion, r.suggestion_kind, r.reason)
# MONDO:0005148 True  MONDO:0005148 None          None   None
# mondo:5148    False None          MONDO:0005148 format malformed
# GO:0006915    False None          None          None   wrong_prefix
```

`mondo:5148` fails the pattern because of its lowercase prefix and short number,
but it is mappable, so `suggestion` holds the canonical form, `suggestion_kind`
is `format`, and `reason` is `malformed`. `GO:0006915` is a well-formed
identifier from a different source, so it is invalid here with no suggestion,
and its reason is `wrong_prefix`.

## Sources

`sources()` lists the source keys biobouncer knows about.

```python
bg.sources()
# ['bto', 'cdd', 'chebi', 'chembl', 'cl', 'clinvar', ...]
```

Read on in the [guide](guide.md) for the checking modes, species and version
awareness, HGVS syntax, and the framework adapters, or jump to the
[API reference](reference.md).

## Acknowledgements

Barret Schloerke and Carson Sievert are the thesis advisors for this work.
Posit Software, PBC funded early work on this package and holds copyright
together with the author.
