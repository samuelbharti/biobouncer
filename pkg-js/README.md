# biobouncer (JavaScript / TypeScript)

<!-- badges: start -->
[![Lifecycle: stable](https://img.shields.io/badge/lifecycle-stable-brightgreen.svg)](https://lifecycle.r-lib.org/articles/stages.html#stable)
[![npm](https://img.shields.io/npm/v/biobouncer)](https://www.npmjs.com/package/biobouncer)
[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.21346522-1682D4)](https://doi.org/10.5281/zenodo.21346522)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/samuelbharti/biobouncer/blob/main/LICENSE)
<!-- badges: end -->

Validate biological identifiers and inputs, the same way and with the same
verdict as the [R and Python packages](https://github.com/samuelbharti/biobouncer).
One small API checks gene symbols, ontology terms, variant formats, and database
identifiers across 50 sources, and returns a result that matches the other two
packages, enforced by a shared conformance corpus.

This is the JavaScript/TypeScript implementation. It is part of the biobouncer
monorepo and shares its identifier spec and corpus with the R and Python
packages.

**Documentation:** [API reference](https://www.samuelbharti.com/biobouncer/js/),
generated from the TypeScript types. The
[R](https://www.samuelbharti.com/biobouncer/r/) and
[Python](https://www.samuelbharti.com/biobouncer/py/) docs cover the same API.

## Install

```sh
npm install biobouncer
```

To work on the package itself, see
[CONTRIBUTING.md](https://github.com/samuelbharti/biobouncer/blob/main/CONTRIBUTING.md).

## Quickstart

```ts
import { checkId, isValidId, report } from "biobouncer";

// pattern mode: is the string well-formed? (offline, synchronous)
isValidId("MONDO:0005148", "mondo"); // true
isValidId("mondo:5148", "mondo"); // false

// A rich, per-item result
checkId("mondo:5148", "mondo")[0];
// { input: "mondo:5148", valid: false, suggestion: "MONDO:0005148", ... }
```

## Clean a column

`report()` validates a whole column; `Report.repair()` substitutes the fixable
values (a retired symbol becomes its successor, a mis-cased id its canonical
form) and leaves valid, unmappable, and missing values unchanged.

```ts
const genes = ["TP53", "MLL", "notagene", null];
const r = report(genes, "hgnc", { how: "cache" });
r.summary;
// { total: 4, valid: 1, invalid: 2, repairable: 1, missing: 1, indeterminate: 0 }
r.repair(); // ["TP53", "KMT2A", "notagene", null]
```

A check takes one value or an array. A finite number or a bigint is checked as
its decimal string, so `9606` is checked as `"9606"`. `NaN` counts as missing,
as `null` and `undefined` do. Any other value, such as a boolean or `Infinity`,
throws a `TypeError`. To check a `Set` or another iterable, pass
`Array.from(values)`.

## Modes

- `pattern` (default): offline shape check.
- `cache`: offline existence against a bundled snapshot.
- `remote`: live existence against the source API.
- `existence`: the snapshot that `version` names, if it is installed, else
  remote, else pattern.

`pattern` and `cache` are synchronous. **A check that needs the network is
asynchronous**: `remote` mode, and `existence` mode when `version` names no
installed snapshot and the source has a resolver. Use the async entry points for
those:

```ts
import { checkIdAsync, isValidIdAsync } from "biobouncer";

await isValidIdAsync("P04637", "uniprot", { how: "remote", species: "homo_sapiens" });
```

Requests to NCBI (RefSeq, ClinVar, dbSNP) are spaced to three a second, or ten
when `NCBI_API_KEY` is set. With a key, the E-utilities requests (RefSeq and
ClinVar) also carry the key and, if `NCBI_EMAIL` is set, your contact address.

The remote transport is injectable, so you can route every call through your own
HTTP client (auth, proxy). A transport that throws is retried, then reported as a
`RemoteError`, and a body returned as a JSON string is parsed:

```ts
import { setRemoteTransport } from "biobouncer";
setRemoteTransport({ get: async (url) => ({ status: 200, body: await myGet(url) }), post: async () => ({ status: 200, body: null }) });
```

## Runtime targets (Node and the browser)

The package ships two builds and modern bundlers pick the right one automatically
through the `browser` export condition, so the same `import "biobouncer"` works on
the server and in the client.

- **Node and server runtimes** (Node, Bun, Deno, Next.js server components and API
  routes, Electron main): all four modes, including `cache`, which reads bundled
  snapshots from disk.
- **The browser** (React, Vite, Next.js client components, any bundler targeting
  the web): `pattern` (pure logic) and `remote` (via `fetch`) work. `cache` needs
  a filesystem, so it is not available client-side: `cache` throws a clear error
  and `snapshots()` returns an empty list instead of breaking the build. Put
  existence checks that need a snapshot on the server, or use `remote`.

It is authored in TypeScript and ships type declarations, so a `.ts`/`.tsx`
project gets full types and autocomplete. There is no browser-only setup: the
browser build has no Node builtins, so a client bundle never fails to resolve
`node:fs` and friends.

## Framework integration (Standard Schema)

`idSchema()` returns a [Standard Schema](https://standardschema.dev) validator, so
it plugs into Zod, Valibot, ArkType, and anything else that speaks the spec:

```ts
import { idSchema } from "biobouncer";
const schema = idSchema("mondo");
await schema["~standard"].validate("MONDO:0005148"); // { value: "MONDO:0005148" }
```

## Names

The API is idiomatic camelCase (`checkId`, `isValidId`, `sourceInfo`;
`Result.sourceDb`), so `JSON.stringify(result)` gives camelCase keys. For the
shared snake_case schema, call `resultDict(result)` for one result or
`payload(results)` for a batch; `JSON.stringify(payload(results))` matches the
JSON the R and Python packages write. Function map:

| Python / R | JavaScript |
| --- | --- |
| `check_id` | `checkId` (+ `checkIdAsync` for remote) |
| `is_valid_id` | `isValidId` (+ `isValidIdAsync`) |
| `report` / `report_id` | `report` -> `Report` (+ `reportAsync`) |
| `synthesize` / `synthesize_ids` | `synthesize` |
| `snapshots` / `biobouncer_snapshots` | `snapshots` |
| `cache_dir` / `biobouncer_cache_dir` | `cacheDir` |
| `schema.result_dict` / `schema.payload` (Python) | `resultDict` / `payload` |

## Guides

- [Check a CSV file in Node](https://www.samuelbharti.com/biobouncer/js/documents/Check_a_CSV_file_in_Node.html):
  check a gene column offline and an rsID column live, and write a checked file.
- [Validate form and request input](https://www.samuelbharti.com/biobouncer/js/documents/Validate_form_and_request_input.html):
  give a hint in the browser and check a request body on the server.

The runnable
[`demo/biobouncer_js.mjs`](https://github.com/samuelbharti/biobouncer/blob/main/demo/biobouncer_js.mjs)
tours every mode.

## Acknowledgements

Barret Schloerke and Carson Sievert advise this work as thesis advisors.
Posit Software, PBC funded early work on this package and holds copyright
together with the author.

## License

MIT. See
[LICENSE](https://github.com/samuelbharti/biobouncer/blob/main/LICENSE).
