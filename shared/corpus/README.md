# shared/corpus

Cross-language conformance cases, one `*.cases.jsonl` file per source. The R,
Python, and JavaScript test suites load these cases and assert the same verdicts,
which is how the three packages are kept in agreement. Remote-mode cases are in
`remote/`, one `<source>.jsonl` file per source, and run against the recorded
responses in `shared/fixtures/remote/`.

The case format is described in `PLAN.md`, section 7.
