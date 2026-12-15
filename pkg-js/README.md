# biobouncer (JavaScript / TypeScript)

<!-- badges: start -->
[![Lifecycle: stable](https://img.shields.io/badge/lifecycle-stable-brightgreen.svg)](https://lifecycle.r-lib.org/articles/stages.html#stable)
[![npm](https://img.shields.io/npm/v/biobouncer)](https://www.npmjs.com/package/biobouncer)
[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.21346522-1682D4)](https://doi.org/10.5281/zenodo.21346522)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/samuelbharti/biobouncer/blob/main/LICENSE)
<!-- badges: end -->

biobouncer checks gene symbols, ontology terms, variant formats, and database
identifiers across 50 sources. This is the JavaScript/TypeScript package. It
shares its identifier spec and a conformance corpus with the
[R and Python packages](https://github.com/samuelbharti/biobouncer), so all three
give the same verdict for the same input.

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
// { input: "mondo:5148", valid: false, suggestion: "MONDO:0005148",
//   suggestionKind: "format", reason: "malformed", ... }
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

`suggestionKind` names the kind of correction:

| Kind | Meaning |
| --- | --- |
| `format` | The same id in its canonical form. |
| `replaced` | The successor of a retired, merged, or obsolete id. |
| `alias` | The approved HGNC symbol that an alias symbol points to. |
| `nearest` | The closest known id by edit distance. It is a guess. |

```ts
checkId(["ERBB1", "MLL", "tp53", "TP52"], "hgnc", { how: "cache" })
  .map((r) => [r.input, r.suggestion, r.suggestionKind]);
// [["ERBB1", "EGFR", "alias"], ["MLL", "KMT2A", "replaced"],
//  ["tp53", "TP53", "format"], ["TP52", "TP53", "nearest"]]
```

`TP52` is not a gene, and the nearest symbol to a typo can be a different gene.
So `repair()` applies `format`, `replaced`, and `alias` suggestions, and
`summary.repairable` counts only those. `repair({ fuzzy: true })` applies a
`nearest` suggestion as well.

Each of these inputs is invalid as written and gets the canonical id as a
`format` suggestion: surrounding whitespace (a no-break space and a byte order
mark included), a CURIE in the wrong case or without padding (`mondo:5148`), a
CURIE with `_` in place of `:` (`MONDO_0005148`), an OBO PURL or identifiers.org
IRI (`https://purl.obolibrary.org/obo/MONDO_0005148`), and an alternative prefix
(`Orphanet:558` for `ORPHA:558`). A one-letter HGVS protein change is valid, and
`normalized` gives the three-letter form (`NP_000537.3:p.R175H` becomes
`NP_000537.3:p.Arg175His`). A versioned Ensembl id and a UniProt isoform are
valid as written; cache and remote modes look up the base id.

A check takes one value or an array. A finite number or a bigint is checked as
its decimal string, so `9606` is checked as `"9606"`. `NaN` counts as missing,
as `null` and `undefined` do. Any other value, such as a boolean or `Infinity`,
throws a `TypeError`. To check a `Set` or another iterable, pass
`Array.from(values)`.

## Reasons

Every invalid result carries a `reason`, one of five codes. A valid result, a
missing input, and an indeterminate remote check have `reason: null`.

| Reason | Meaning |
| --- | --- |
| `wrong_prefix` | A CURIE with another source's prefix, such as `GO:0006915` for `mondo`. |
| `malformed` | Not the source's shape, including whitespace and anything a `format` suggestion fixes. |
| `species_mismatch` | A well-formed id of another species than the one asked for. |
| `not_current` | Known to the source but retired, obsolete, merged, secondary, withdrawn, or a previous or alias symbol. |
| `not_found` | Well formed, but not in the snapshot or not at the source. |

Only a source with a CURIE prefix, such as `mondo`, `go`, or `mgi`, gives
`wrong_prefix`. Pattern mode gives the first three codes. Cache mode gives all
but `species_mismatch`, since it takes no species, and remote mode gives all
five. Existence mode gives the reason of the mode that answered.

```ts
checkId("GO:0006915", "mondo")[0].reason; // "wrong_prefix"
checkId("ENSMUSG00000059552", "ensembl", { species: "human" })[0].reason;
// "species_mismatch"
checkId(["tp53", "MLL", "TP52", "NOTAGENE"], "hgnc", { how: "cache" })
  .map((r) => [r.input, r.suggestion, r.reason]);
// [["tp53", "TP53", "malformed"], ["MLL", "KMT2A", "not_current"],
//  ["TP52", "TP53", "not_found"], ["NOTAGENE", null, "not_found"]]
```

`tp53` differs from `TP53` only by case, which a `format` suggestion fixes, so
it is `malformed`. `TP52` keeps `not_found`: its suggestion is a `nearest`
guess. When more than one code applies, the first in the table wins, so
`" GO:0006915 "` in a `mondo` column is `wrong_prefix`, not `malformed`, and a
mouse id written in lowercase and checked as human is `malformed`.

## Modes

- `pattern` (default): offline shape check.
- `cache`: offline existence against a snapshot.
- `remote`: live existence against the source API.
- `existence`: the strongest check available. A named `version` reads that
  snapshot. With no `version`, it reads the default snapshot, else asks the
  source API when the source has a resolver, else checks the pattern. Each
  result's `how` names the mode that answered.

With no `version`, `cache` mode reads the source's pinned snapshot (the full
HGNC set ships with the package) or else the newest snapshot `pull()`
downloaded. It never falls back to the small `sample` snapshot that ships for
each snapshot source; pass `{ version: "sample" }` to read it. With nothing
installed, a check throws:

```text
MissingSnapshotError: No snapshot of 'mondo' is installed. Run pull('mondo') to download one, or pass { version: "sample" } to use the small bundled sample.
```

`pull()` downloads a full dated snapshot for HGNC and for the twelve OBO
ontologies that have a builder, and returns the path of the file it wrote:

```ts
import { pull } from "biobouncer";
await pull("mondo"); // writes <cacheDir>/mondo/<version>.txt
```

Snapshots live in `cacheDir()`, which is the folder the Python package uses, so a
snapshot that either package pulled is read by both. Set `BIOBOUNCER_CACHE_DIR`
to use another folder.

`pattern` and `cache` are synchronous. **A check that needs the network is
asynchronous**: `remote` mode, and `existence` mode when `version` names no
installed snapshot and the source has a resolver. Use the async entry points for
those:

```ts
import { checkIdAsync, isValidIdAsync } from "biobouncer";

await isValidIdAsync("P04637", "uniprot", { how: "remote", species: "homo_sapiens" });
```

`onError: "indeterminate"` keeps a batch going when one id cannot be checked:
that id comes back with `valid` set to `null` (`isValidIdAsync` gives `null`)
and the failure message in `error`. `refresh: true` skips the on-disk answer cache.

Lookups run one at a time by default. Set `BIOBOUNCER_REMOTE_WORKERS` to the
number of lookups to keep in flight; the results keep the input order.
Requests to NCBI (RefSeq, ClinVar, dbSNP) are spaced to three a second. With
`NCBI_API_KEY` set, the E-utilities requests (RefSeq and ClinVar) carry the key
and, if `NCBI_EMAIL` is set, your contact address, and go at ten a second. The
dbSNP API does not take the key and stays at three.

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
  a filesystem, so it is not available client-side: `cache` and `pull()` throw a
  `MissingDependencyError` and `snapshots()` returns an empty list instead of
  breaking the build. Put existence checks that need a snapshot on the server,
  or use `remote`.

The package is written in TypeScript and ships type declarations. The browser
build imports no Node builtins, so a client bundle needs no extra setup.

## Framework integration (Standard Schema)

`idSchema()` returns a [Standard Schema](https://standardschema.dev) validator, so
it plugs into Zod, Valibot, ArkType, and anything else that speaks the spec:

```ts
import { idSchema } from "biobouncer";
const schema = idSchema("mondo");
schema["~standard"].validate("MONDO:0005148"); // { value: "MONDO:0005148" }
schema["~standard"].validate("mondo:5148");
// { issues: [{ message: "'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148?" }] }
```

In `pattern` and `cache` mode, `validate` returns its result directly; in
`remote` and `existence` mode it returns a Promise. `idSchema()` takes the
options of `checkId()`, and checks the source, `how`, `onError`, and `species`
when it is built, so a typo throws at once.

## Species

`species` takes the species name (`"homo_sapiens"`), its common name
(`"human"`), or an NCBI taxon id (`9606` or `"9606"`), in any case. The result's
`species` is the canonical name. A value the source does not list throws
`UnknownSpeciesError`, which names what the source accepts:

```text
UnknownSpeciesError: Unknown species 'platypus' for 'ensembl'. Use one of: homo_sapiens (human, taxon 9606), mus_musculus (mouse, taxon 10090), rattus_norvegicus (rat, taxon 10116), danio_rerio (zebrafish, taxon 7955), gallus_gallus (chicken, taxon 9031), bos_taurus (cow, taxon 9913), sus_scrofa (pig, taxon 9823), canis_lupus_familiaris (dog, taxon 9615).
```

A source that does not check species ignores the argument and sets the result's
`species` to `null`. Each such call emits one `SpeciesIgnoredWarning` process
warning in Node, or one `console.warn` in the browser.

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
| `pull` / `biobouncer_pull` | `pull` (async) |
| `schema.result_dict` / `schema.payload` (Python) | `resultDict` / `payload` |

## Guides

- [Check a CSV file in Node](https://www.samuelbharti.com/biobouncer/js/documents/Check_a_CSV_file_in_Node.html):
  check a gene column offline and an rsID column live, and write a checked file.
- [Validate form and request input](https://www.samuelbharti.com/biobouncer/js/documents/Validate_form_and_request_input.html):
  give a hint in the browser and check a request body on the server.

The runnable
[`demo/biobouncer_js.mjs`](https://github.com/samuelbharti/biobouncer/blob/main/demo/biobouncer_js.mjs)
runs `pattern`, `cache`, and `remote` mode and the Standard Schema adapter.

## Acknowledgements

Barret Schloerke and Carson Sievert are the thesis advisors for this work.
Posit Software, PBC funded early work on this package and holds copyright
together with the author.

## License

MIT. See
[LICENSE](https://github.com/samuelbharti/biobouncer/blob/main/LICENSE).
