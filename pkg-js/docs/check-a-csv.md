---
title: Check a CSV file in Node
group: Guides
---

A variant table often carries a gene symbol and a dbSNP rsID on each row. Before
the table feeds an annotation step, two questions need an answer: is each gene
symbol an approved HGNC symbol, and does each rsID still exist? This guide
answers both with one Node script. The gene check runs offline against the HGNC
snapshot that ships with the package. The rsID check asks dbSNP live.

The input, `variants.csv`:

```text
variant,gene,rsid
APOE e4,APOE,rs429358
APOE e2,APOE,rs7412
HBB sickle,HBB,rs334
CFTR F508del,cftr,rs113993960
MTHFR C677T,MTHFR,rs1801133
old record,MLL,rs3200542
typo,BRAC2,rs99999999999
```

## Read the file

This file has no quoted fields, so splitting on commas is enough. For real data,
use a CSV parser such as `csv-parse`.

```js
import { readFileSync, writeFileSync } from "node:fs";
import { checkIdAsync, report } from "biobouncer";

const [header, ...lines] = readFileSync("variants.csv", "utf8").trim().split(/\r?\n/);
const columns = header.split(",");
const rows = lines.map((line) =>
  Object.fromEntries(line.split(",").map((v, i) => [columns[i], v])),
);
```

## Check the gene symbols offline

`report()` checks a whole column in one call. In `cache` mode it looks each
symbol up in the bundled HGNC snapshot, so it needs no network.

```js
const genes = report(rows.map((r) => r.gene), "hgnc", { how: "cache" });
console.log(genes.summary);
genes.results.forEach((r, i) => {
  if (r.valid === false)
    console.log(rows[i].variant, "|", r.input, "->", r.suggestion, r.suggestionKind, r.reason);
});
console.log(JSON.stringify(genes.repair()));
```

```text
{
  total: 7,
  valid: 4,
  invalid: 3,
  repairable: 2,
  missing: 0,
  indeterminate: 0
}
CFTR F508del | cftr -> CFTR format malformed
old record | MLL -> KMT2A replaced not_current
typo | BRAC2 -> PRAC2 nearest not_found
["APOE","APOE","HBB","CFTR","MTHFR","KMT2A","BRAC2"]
```

Three symbols are not approved, and each one has a suggestion. Its
`suggestionKind` says where the suggestion comes from, and `reason` says why the
symbol failed:

- `cftr` is `CFTR` in the wrong case, a `format` suggestion. A case problem is
  `malformed`.
- `MLL` is a previous symbol. HGNC renamed the gene `KMT2A`, so the suggestion
  is `replaced` and the reason is `not_current`.
- `BRAC2` is a typo, and its suggestion is wrong. `PRAC2` is the approved symbol
  nearest in spelling, but the row meant `BRCA2`. The kind is `nearest`, and the
  reason is `not_found`: no approved or previous symbol matches.

The first two suggestions come from HGNC's own records. The third is a guess by
edit distance, and a guess can name a different gene. So `summary` counts two
repairable symbols, and `Report.repair()` replaces `cftr` and `MLL` and leaves
`BRAC2` as it is. `repair({ fuzzy: true })` applies the guess as well. The script
below writes each suggestion next to its input for a person to review.

## Check the rsIDs live

`checkIdAsync()` in `remote` mode asks the dbSNP API about each rsID. With
`onError: "indeterminate"`, a request that fails does not stop the batch: that
row comes back with `valid` set to `null` and the failure message in `error`,
and the other rows still get a verdict.

```js
const rsids = await checkIdAsync(rows.map((r) => r.rsid), "dbsnp", {
  how: "remote",
  onError: "indeterminate",
});
rsids.forEach((r, i) => {
  if (r.valid !== true)
    console.log(rows[i].variant, "|", r.input, r.valid, r.suggestion, r.reason, r.error);
});
```

```text
old record | rs3200542 false rs7412 not_current null
typo | rs99999999999 false null not_found null
```

`rs3200542` was merged into `rs7412`, so it is `not_current`, and the current
rsID is its suggestion. `rs99999999999` does not exist, so it is `not_found`.

Requests to NCBI services, dbSNP included, are spaced to three a second.
`NCBI_API_KEY` raises only the E-utilities requests of RefSeq and ClinVar to ten
a second; dbSNP stays at three. Set `BIOBOUNCER_REMOTE_WORKERS` to keep several
lookups in flight at once; the spacing still holds per host. Each answer is
cached on disk, so a second run does not ask dbSNP again. Set `BIOBOUNCER_REMOTE_TTL` to a number of seconds to make cached answers
expire.

## Write the checked file

```js
const rsidStatus = (r) =>
  r.valid === true ? "ok"
  : r.suggestion ? `merged into ${r.suggestion}`
  : r.valid === false ? "not found"
  : "unchecked";

const out = [
  "variant,gene,gene_suggestion,rsid,rsid_status",
  ...rows.map((row, i) =>
    [row.variant, row.gene, genes.results[i].suggestion ?? "", row.rsid, rsidStatus(rsids[i])].join(","),
  ),
].join("\n");
writeFileSync("variants.checked.csv", `${out}\n`);
```

`variants.checked.csv`:

```text
variant,gene,gene_suggestion,rsid,rsid_status
APOE e4,APOE,,rs429358,ok
APOE e2,APOE,,rs7412,ok
HBB sickle,HBB,,rs334,ok
CFTR F508del,cftr,CFTR,rs113993960,ok
MTHFR C677T,MTHFR,,rs1801133,ok
old record,MLL,KMT2A,rs3200542,merged into rs7412
typo,BRAC2,PRAC2,rs99999999999,not found
```

A row with an empty `gene_suggestion` and `ok` in `rsid_status` passed both
checks. Every other row needs a look before the table goes further.
