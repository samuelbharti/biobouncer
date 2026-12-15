# Gate a pipeline step

A pipeline that reads a gene list, a panel, or a sample sheet runs for minutes
or hours before a bad identifier shows up as an empty join or a missing row. A
check at the start of the run stops it before any of that time is spent. The
`biobouncer` command does this from any workflow tool, because it exits non-zero
when an input is invalid.

The gene list, `genes.txt`:

```text
TP53
BRCA1
MLL
KRAS
notagene
```

## Check the list from the shell

```console
$ biobouncer check --source hgnc --how cache --file genes.txt
ok    TP53
ok    BRCA1
FAIL  MLL  not_current; did you mean KMT2A? (replaced)
ok    KRAS
FAIL  notagene  not_found
$ echo $?
1
```

`cache` mode checks each symbol against the HGNC snapshot that ships with the
package, so the check is offline and gives the same answer on every machine.
`MLL` is a previous symbol, and HGNC's record names `KMT2A` as the current one,
so its reason is `not_current` and the suggestion's kind is `replaced`.
`notagene` is not a symbol at all, so its reason is `not_found`.

A summary line, `2 of 5 invalid for hgnc (cache mode)`, goes to standard error,
so redirecting standard output captures only the verdicts.

The exit code is `0` when every id is valid, `1` when any is invalid, `2` for a
usage error such as an unknown source or an unreadable file, and `3` when a
remote check cannot reach its source. See [Command line](cli.md) for every
option.

## Keep a report a script can read

`--format json` writes a versioned envelope with counts and one record per id.
`--invalid-only` keeps only the failures.

```console
$ biobouncer check --source hgnc --how cache --format json --invalid-only --file genes.txt
{
  "schema_version": "3",
  "summary": {
    "total": 5,
    "valid": 3,
    "invalid": 2,
    "repairable": 1,
    "missing": 0,
    "indeterminate": 0
  },
  "results": [
    {
      "input": "MLL",
      "valid": false,
      "normalized": null,
      "suggestion": "KMT2A",
      "suggestion_kind": "replaced",
      "reason": "not_current",
      "source_db": "hgnc",
      "version": "2026-07-07",
      "species": null,
      "how": "cache",
      "error": null
    },
    {
      "input": "notagene",
      "valid": false,
      "normalized": null,
      "suggestion": null,
      "suggestion_kind": null,
      "reason": "not_found",
      "source_db": "hgnc",
      "version": "2026-07-07",
      "species": null,
      "how": "cache",
      "error": null
    }
  ]
}
```

Each record carries the snapshot `version` it was checked against, so the report
says which HGNC release judged the list.

## A Snakemake rule

The check runs as its own rule, and the analysis rule takes the check's output as
an input, so Snakemake never starts the analysis on a list that failed. The
report goes to the rule's log, which Snakemake keeps when a rule fails. A rule's
regular output is deleted on failure.

```python
rule all:
    input:
        "results/genes.sorted.txt",


# Stop the run before any analysis when a gene symbol is not approved.
# The report goes to the log, which Snakemake keeps when the rule fails.
rule check_genes:
    input:
        "config/genes.txt",
    output:
        touch("results/checks/genes.ok"),
    log:
        "logs/check_genes.tsv",
    shell:
        "biobouncer check --source hgnc --how cache --format tsv "
        "--file {input} > {log}"


# Stands in for the real analysis. It runs only after the check passes.
rule analysis:
    input:
        genes="config/genes.txt",
        checked="results/checks/genes.ok",
    output:
        "results/genes.sorted.txt",
    shell:
        "sort {input.genes} > {output}"
```

With the list above, `snakemake --cores 1` (Snakemake 9.27) stops at the check:

```text
Error in rule check_genes:
    message: None
    jobid: 2
    input: config/genes.txt
    output: results/checks/genes.ok
    log: logs/check_genes.tsv (check log file(s) for error details)
    shell:
        biobouncer check --source hgnc --how cache --format tsv --file config/genes.txt > logs/check_genes.tsv
        (command exited with non-zero exit code)
```

and the log names the problem:

```text
input	valid	normalized	suggestion	suggestion_kind	reason	error
TP53	true	TP53
BRCA1	true	BRCA1
MLL	false		KMT2A	replaced	not_current
KRAS	true	KRAS
notagene	false				not_found
```

With `MLL` replaced by `KMT2A` and `notagene` removed, the same command runs all
three steps:

```text
3 of 3 steps (100%) done
```

## A Nextflow process

The same idea in Nextflow: a process whose script fails on a non-zero exit. Its
report is the process output, so a downstream process can take it as an input
and run only after the check passes. With the default error strategy, Nextflow
stops the run when a process fails.

```groovy
process CHECK_GENES {
    input:
    path genes

    output:
    path "genes.checked.tsv"

    script:
    """
    biobouncer check --source hgnc --how cache --format tsv --file ${genes} > genes.checked.tsv
    """
}
```

## Choose the mode for a gate

- `cache` gives the same answer on every run, which is what a gate needs. The
  answer comes from a pinned snapshot, and the snapshot version is in every
  record. Name the snapshot with `--version 2026-07-07` to keep it fixed across
  releases of the package. `biobouncer pull --source hgnc` downloads a newer snapshot when you
  want one.
- `pattern` checks only the shape, so it suits sources that have no snapshot.
- `remote` asks the live source, so its answer can change between runs and the
  run needs a network. A source that cannot be reached gives exit code `3`, which
  a pipeline can treat as a retry and not as bad input.
