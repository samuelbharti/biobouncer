# biobouncer demo

This folder has a Python notebook, an R notebook, and a JavaScript script for
[biobouncer](https://github.com/samuelbharti/biobouncer). All three run the seven
steps below on the data in `data/`, and they return the same verdicts.

1. **Discover**: `sources()` (50 databases) and `source_info()`
2. **Snapshots**: the bundled offline data (`snapshots()`, `cache_dir()`)
3. **`pattern` mode**: the shape of the string (offline)
4. **`cache` mode**: existence in a snapshot, and repair of renamed and obsolete
   ids (offline)
5. **`pattern` across many sources**: UniProt, Ensembl, RefSeq, dbSNP, HGVS, ChEBI
6. **`remote` mode**: a live API check, species aware (needs a network, skips
   cleanly without one)
7. **Framework integration**: pandera and pydantic in Python, checkmate and
   assertr in R, a Standard Schema adapter in JavaScript

## Files

```text
demo/
├── biobouncer_python.ipynb   # Python notebook
├── biobouncer_r.ipynb        # R notebook
├── biobouncer_js.mjs         # JavaScript script
├── data/
│   ├── associations.csv      # messy gene / disease / process table
│   └── identifiers.csv       # mixed accessions across databases
└── pyproject.toml            # Python dependencies for the demo
```

The data is deliberately messy: retired gene symbols (`MLL` is now `KMT2A`,
`CARS` is now `CARS1`), an obsolete GO term (`GO:0006917` is now `GO:0006915`), a
mis-cased id (`mondo:5148`), values that do not exist (`notagene`,
`MONDO:9999999`, `GO:9999999`), and missing values.

## Run it

Each notebook's first cell installs biobouncer, so opening the notebook and
running all cells is enough. The cell is safe to re-run.

For the Python notebook, this directory is a uv project:

```sh
cd demo
uv run jupyter lab
```

For the R notebook you need Jupyter with
[IRkernel](https://irkernel.github.io/installation/), or you can open it in any
environment that runs R notebooks. The notebooks name the stock `python3` and
`ir` kernels, so they should open without any per-machine setup.

The JavaScript demo is a plain script. Build the package from the checkout, then
run it with Node:

```sh
npm --prefix pkg-js run build
node demo/biobouncer_js.mjs
```

`remote` mode reaches live APIs. Those cells are wrapped in `try`/`except` in
Python, `tryCatch` in R, and `try`/`catch` in JavaScript, so all three run
offline too. `pattern` and `cache` never touch the network, and `existence`
reaches it only when no snapshot answers.

## These demos are tested

`.github/workflows/demo.yml` runs all three against the current checkout on
every pull request that touches the packages, the shared spec, or the demo
itself. The install cell is skipped there so CI exercises the code in the
repository, not the last release. If a change breaks the demo, the pull
request fails.

To run the same checks yourself, from the repository root:

```sh
python tools/run_demo.py python   # execute the Python notebook
python tools/run_demo.py r        # run the R notebook's code through Rscript
python tools/run_demo.py js       # run the JS script (build pkg-js first)
```

Add `--save` to the Python command to write the executed outputs back into the
notebook, which is how the stored outputs are kept current with the package.
