# Validate API input

A service that stores gene-disease associations, or launches an analysis from a
form, takes identifiers from people and from other programs. A check at the
boundary keeps a bad id out of the database, and a good error message tells the
caller how to fix the request. This page builds that check with pydantic and
serves it from FastAPI.

## A field type from biobouncer

`biobouncer.types.Id` returns a pydantic string type that checks one source.

```python
from pydantic import BaseModel, ValidationError
from biobouncer.types import Id


class Row(BaseModel):
    disease: Id("mondo")


print(Row(disease="MONDO:0005148"))
# disease='MONDO:0005148'

Row(disease="mondo:5148")
```

```text
1 validation error for Row
disease
  Value error, 'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148? [type=value_error, input_value='mondo:5148', input_type=str]
```

The error names the fix when biobouncer has one. A valid value is returned as
given.

## One type per field

`Id` takes the arguments of `check_id()`, so each field can use its own source
and mode.

```python
GeneSymbol = Id("hgnc", how="cache")
DiseaseId = Id("mondo")


class Association(BaseModel):
    gene: GeneSymbol
    disease: DiseaseId


Association(gene="MLL", disease="mondo:5148")
```

```text
2 validation errors for Association
gene
  Value error, 'MLL' is not a valid hgnc id; did you mean KMT2A? [type=value_error, input_value='MLL', input_type=str]
disease
  Value error, 'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148? [type=value_error, input_value='mondo:5148', input_type=str]
```

The gene field uses `cache` mode, so it checks the symbol against the bundled
HGNC snapshot: `TP53` passes because it is an approved symbol, not only because
it looks like one. The snapshot is read once and kept in memory, so the check
adds little to each request.

A suggestion in an error message is a hint for a person, which makes it a safe
place for every kind of suggestion. Do not apply one to stored data without a
look at its `suggestion_kind` from `check_id()`: a `nearest` suggestion for a
gene symbol is the closest approved symbol by spelling, which may be a different
gene.

## Serve it from FastAPI

FastAPI validates a request body against the model and answers `422` with the
pydantic errors when it fails, so the hint reaches the caller with no extra code.

```python
from fastapi import FastAPI

app = FastAPI()


@app.post("/associations")
def add_association(association: Association) -> Association:
    return association
```

Two requests, made with FastAPI's `TestClient`:

```python
from fastapi.testclient import TestClient

client = TestClient(app)
client.post("/associations", json={"gene": "TP53", "disease": "MONDO:0005148"})
# 200 {'gene': 'TP53', 'disease': 'MONDO:0005148'}

client.post("/associations", json={"gene": "MLL", "disease": "mondo:5148"})
# 422
```

The body of the `422` answer:

```json
{
  "detail": [
    {
      "type": "value_error",
      "loc": ["body", "gene"],
      "msg": "Value error, 'MLL' is not a valid hgnc id; did you mean KMT2A?",
      "input": "MLL",
      "ctx": {"error": {}}
    },
    {
      "type": "value_error",
      "loc": ["body", "disease"],
      "msg": "Value error, 'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148?",
      "input": "mondo:5148",
      "ctx": {"error": {}}
    }
  ]
}
```

## Choose the mode for a request

- `pattern` and `cache` answer in-process with no network, so they suit a check
  on every request.
- `remote` asks the source API, which adds a network round trip to the request
  and fails when the source is down. By default a failed lookup raises
  `RemoteError`, which FastAPI answers with a `500`. Pass
  `on_error="indeterminate"` to `Id()` to turn it into a validation error, so
  the caller gets a `422` that says the id could not be checked:

```text
1 validation error for Live
disease
  Value error, 'MONDO:0005148' could not be checked against mondo: connection refused [type=value_error, input_value='MONDO:0005148', input_type=str]
```
