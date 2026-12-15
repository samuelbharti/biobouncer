# Contributing to biobouncer

Thanks for helping. This guide covers the workflow and the local tooling.

## Repository layout

- `shared/` is the single source of truth: source definitions and the
  conformance corpus.
- `pkg-r/` is the R package. `pkg-py/` is the Python package. `pkg-js/` is the
  JavaScript/TypeScript package.
- `tools/sync_shared.py` vendors `shared/` into each package.
- `PLAN.md` has the architecture and the phased plan. `CLAUDE.md` is the short
  conventions digest.

## Branches and commits

- `main` is protected. Do not commit to it directly. Open a pull request.
- Name branches with a type prefix: `feat/<slug>`, `fix/<slug>`, or
  `chore/<slug>`.
- Use Conventional Commit messages, for example `feat: add efo pattern`. Keep
  commits small and focused. The commit-msg hook checks the format.
- The PR title also follows Conventional Commits. A CI check enforces it.

## Local setup

Install the git hooks once:

```sh
prek install --install-hooks
prek install --hook-type commit-msg
```

Then before every push:

```sh
prek run --all-files
```

The hooks run air (R formatting), ruff (Python lint and format), Biome
(JavaScript/TypeScript lint and format), and a set of general checks. In CI, R
work also runs `R CMD check` and lintr, Python work runs ruff and pytest, and
JavaScript work runs Biome, the type check, the build, and the tests.

## Editing the shared spec

Edit files under `shared/`, never the vendored copies under `pkg-r/inst/extdata/`,
`pkg-py/src/biobouncer/_data/`, or `pkg-js/src/_data/`. After editing, run:

```sh
python tools/sync_shared.py
```

The drift CI job fails if the vendored copies do not match a fresh sync.

## Adding a source

Adding a source is declarative. A pattern-only source needs no code in any
package, only data:

1. Create `shared/sources/<key>.yaml` with `key`, `name`, `description`, and a
   `pattern` (an ASCII regex, so R PCRE, Python `re`, and JavaScript `RegExp`
   agree). Add the optional blocks below only if the source needs them.
2. Add cases to `shared/corpus/<key>.cases.jsonl`, one JSON object per line with
   `input`, `source_db`, `how`, and the expected `valid` (and `normalized`, or
   `suggestion` with its `suggestion_kind`, and for an invalid case its
   `reason`). The R, Python, and JavaScript suites all run these same cases, so
   they define cross-language parity. Cover valid shapes and the ways an input
   can be wrong. `shared/corpus/README.md` lists every key a case can carry.
3. Run `python tools/check_sources.py` to validate the spec, then
   `python tools/sync_shared.py`, then the R, Python, and JavaScript test
   suites.

The optional blocks:

- `normalize` builds a repair candidate for an input that fails the pattern:
  `case: upper` or `case: lower` folds the whole string. `keep_prefix` names a
  literal prefix that keeps the spelling given here when the input starts with
  it in any case; only the rest folds. A source with a `curie` block repairs
  through that block instead, so `normalize` has no effect there.
- `curie` describes a `PREFIX:local` id. `prefix` is the canonical prefix and
  `pad_to` the width of a numeric local id, so `mondo:5148` suggests
  `MONDO:0005148`. `alt_prefixes` lists other prefixes that name the same
  source (Orphanet lists `Orphanet` beside `ORPHA`). `iri_bases` lists the IRI
  bases whose IRIs are repaired to the CURIE, such as
  `http://purl.obolibrary.org/obo/`; each ends in `/` or `#`, and an IRI in
  http or https matches. The underscore form (`MONDO_0005148`) is repaired for
  every `curie` source. A prefix holds no `:` or `_`, and no two prefixes of a
  source differ only in case.
- `species` maps species to the ids of a species-aware source; set
  `species_aware: true` exactly when the block is present. `scheme` is
  `ensembl_prefix` or `uniprot_organism`. Each entry under `map` has the
  canonical `name` (`homo_sapiens`), a `common` name (`human`), a positive
  `taxon` id, and for `ensembl_prefix` the id `prefix`. A caller can give a
  species by any of the three, so names, common names, and taxon ids are unique
  within the map.
- `base_id` has one key, `strip`: an anchored regex (ending in `$`) that removes
  a version or isoform suffix, such as `'\.[0-9]+$'` for Ensembl. The base id is
  what the cache membership test, the species check, and remote lookups read;
  the result keeps the form given. The `example` holds no suffix.
- `protein_one_letter` (HGVS only) lists the one-letter protein forms that are
  valid and normalize to three-letter codes. `pattern` matches a one-letter
  protein description, `codes` maps each one-letter code (and `*`) to its
  three-letter code, and `examples` maps one-letter inputs to the expected
  three-letter form, which `tools/check_sources.py` verifies.
- `cache` names a snapshot builder and `remote` a resolver; see below.

A snapshot can ship a `<version>.retired.tsv` sidecar beside its id list, one
`retired<TAB>successor` line per retired id. An optional third field `alias`
marks an alias (an HGNC alias symbol) whose successor is the approved id;
without it the line is a replacement. `shared/snapshots/README.md` has the
format.

Many sources start life this way, as pattern-only data, before any builder or
resolver exists. A source that also needs a cache builder or a remote resolver
adds those in each package; see the existing resolvers for the shape.

## Secrets

Never commit secrets. Put local values in `.env` (gitignored) using
`.env.example` as a template. For a file whose name is itself sensitive, add it
to `.git/info/exclude`, which is never committed, instead of to `.gitignore`.
See `SECURITY.md`.
