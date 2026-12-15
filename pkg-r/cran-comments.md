# cran-comments

## Update

This is an update from 0.1.4 to 0.3.0. Version 0.2.0 was released for Python
and JavaScript only, so NEWS.md lists the changes since 0.1.4 under both 0.3.0
and 0.2.0.

`Authors@R` changed since 0.1.4: two thesis advisors are added with role
`ths`, and Posit Software, PBC with roles `cph` and `fnd`. The LICENSE file
lists both copyright holders.

## R CMD check results

0 errors | 0 warnings | 2 notes

* The CRAN incoming check reports `https://ror.org/03wc8by49` as possibly
  invalid, with status 429 (Too Many Requests), and so flags the ROR ID in
  `Authors@R` as possibly invalid. The ID is active: the ROR API at
  `https://api.ror.org/v2/organizations/03wc8by49` returns Posit.
* A `''NULL''` folder in the check directory. It appears only in the local
  Windows check and is not part of the package.

## Test environments

* Local: Windows 11, R 4.6.1
* GitHub Actions: ubuntu-latest (R-devel, R-release, R-oldrel-1),
  windows-latest (R-release), macos-latest (R-release)

## Reverse dependencies

There are no reverse dependencies on CRAN.

## Notes for the reviewer

* The package validates biological identifiers offline by default. The default
  test suite, examples, and the vignette do not access the network; the live
  "remote" mode is exercised only by opt-in tests gated behind the
  `BIOBOUNCER_REMOTE_TESTS` environment variable.
* Downloaded snapshots are written under `tools::R_user_dir("biobouncer",
  "cache")`, and only when the user calls `biobouncer_pull()`. Nothing is written
  to the user's home filespace or the package library.
* The one `\dontrun{}` in the package wraps the `biobouncer_pull()` example. That
  example is kept unrun, not wrapped in `\donttest{}`, because it needs a
  network connection and writes a snapshot into the user cache directory, so it
  is not safe to run during a check. Every other example runs.
