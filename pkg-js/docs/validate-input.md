---
title: Validate form and request input
group: Guides
---

A web app that takes identifiers from people can check them in two places: in
the browser, to give a hint while the person types, and on the server, before
anything is stored. biobouncer runs in both. The browser build supports
`pattern` and `remote` mode. The Node build adds `cache` mode, which reads the
bundled snapshots from disk.

## A hint in the browser

`pattern` mode is synchronous and needs no network, so it can run on every
keystroke. `checkId()` returns a suggestion for a value that can be fixed, which
makes a more useful message than "invalid".

```js
import { checkId } from "biobouncer";

function hintFor(value, sourceDb) {
  const [result] = checkId(value, sourceDb);
  if (result.valid) return null;
  return result.suggestion
    ? `Not a valid ${sourceDb} id. Did you mean ${result.suggestion}?`
    : `Not a valid ${sourceDb} id.`;
}

for (const v of ["MONDO:0005148", "mondo:5148", "diabetes"]) {
  console.log(JSON.stringify(v), "->", hintFor(v, "mondo"));
}
```

```text
"MONDO:0005148" -> null
"mondo:5148" -> Not a valid mondo id. Did you mean MONDO:0005148?
"diabetes" -> Not a valid mondo id.
```

This output comes from the browser build, run in Node with
`node --conditions=browser`. Call `hintFor` from an input's `input` event, or
from a form library's field validator.

There is no snapshot on disk in the browser, so `cache` mode throws:

```text
MissingDependencyError - cache mode needs a filesystem and is not available in the browser; use pattern or remote mode
```

Check existence on the server, or use `remote` mode.

## A check on the server

`idSchema()` returns a [Standard Schema](https://standardschema.dev) validator,
so any library that accepts Standard Schema can use it as is. The example below
calls it by hand inside a plain `node:http` server, so it needs no framework.

```js
import { createServer } from "node:http";
import { idSchema } from "biobouncer";

const fields = { gene: idSchema("hgnc", { how: "cache" }), disease: idSchema("mondo") };

async function validateBody(body) {
  const issues = [];
  for (const [name, schema] of Object.entries(fields)) {
    const out = await schema["~standard"].validate(body[name]);
    if (out.issues) issues.push(...out.issues.map((i) => ({ field: name, message: i.message })));
  }
  return issues;
}

const server = createServer(async (req, res) => {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  const issues = await validateBody(JSON.parse(raw || "{}"));
  res.writeHead(issues.length ? 422 : 201, { "content-type": "application/json" });
  res.end(JSON.stringify(issues.length ? { issues } : { ok: true }));
});
```

Two requests to `POST /associations`, one with clean input and one with a
previous gene symbol and a mis-cased disease id:

```text
{"gene": "TP53", "disease": "MONDO:0005148"}  -> 201 {"ok":true}
{"gene": "MLL", "disease": "mondo:5148"}      -> 422 {"issues":[{"field":"gene","message":"'MLL' is not a valid hgnc id; did you mean KMT2A?"},{"field":"disease","message":"'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148?"}]}
```

The gene field uses `cache` mode, so the server confirms that `TP53` is an
approved symbol, not only that it is well-formed. The 422 body names each field
and its fix, which a client can show next to the input.

Both fields here validate synchronously: in `pattern` and `cache` mode,
`validate` returns its result directly, and `await` passes it through. A schema
in `remote` or `existence` mode returns a Promise, since it may ask the source.
`idSchema()` checks the source name, `how`, `onError`, and `species` when it is
built, so a typo in a field definition throws when the server starts, not on the
first request:

```text
UnknownSourceError - unknown source: mondoo
```

`idSchema()` takes the options of `checkId()`, `onError` and `refresh` included.
Under `onError: "indeterminate"`, a value whose remote check could not complete
fails with a message that gives the reason:
`'X' could not be checked against mondo: <reason>`.
