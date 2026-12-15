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
   agree). Add optional `normalize`, `curie`, `species`, `cache`, or `remote`
   blocks only if the source needs them. A `normalize` block builds a repair
   candidate for an input that fails the pattern: `case: upper` or
   `case: lower` folds the whole string. `keep_prefix` names a literal prefix
   that keeps the spelling given here when the input starts with it in any
   case; only the rest folds. A source with a `curie` block repairs through
   that block instead, so `normalize` has no effect there.
2. Add cases to `shared/corpus/<key>.cases.jsonl`, one JSON object per line with
   `input`, `source_db`, `how`, and the expected `valid` (and `normalized` or
   `suggestion`). The R, Python, and JavaScript suites all run these same cases,
   so they define cross-language parity. Cover valid shapes and the
   ways an input can be wrong.
3. Run `python tools/check_sources.py` to validate the spec, then
   `python tools/sync_shared.py`, then the R, Python, and JavaScript test
   suites.

Many sources start life this way, as pattern-only data, before any builder or
resolver exists. A source that also needs a cache builder or a remote resolver
adds those in each package; see the existing resolvers for the shape.

## Secrets

Never commit secrets. Put local values in `.env` (gitignored) using
`.env.example` as a template. For a file whose name is itself sensitive, add it
to `.git/info/exclude`, which is never committed, instead of to `.gitignore`.
See `SECURITY.md`.
