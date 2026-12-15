test_that(".parse_obo extracts the version and only matching ids", {
  lines <- c(
    "format-version: 1.2",
    "data-version: releases/2026-07-06",
    "",
    "[Term]",
    "id: MONDO:0005148",
    "name: type 2 diabetes mellitus",
    "",
    "[Term]",
    "id: MONDO:0007739",
    "",
    "[Typedef]",
    "id: RO:0002211"
  )
  parsed <- .parse_obo(lines, .get_source("mondo")$pattern)
  expect_identical(parsed$version, "2026-07-06")
  expect_identical(parsed$ids, c("MONDO:0005148", "MONDO:0007739"))
})

test_that(".parse_hgnc_tsv extracts approved symbols and a retired map", {
  tab <- "\t"
  row <- function(...) paste(c(...), collapse = tab)
  lines <- c(
    row("symbol", "status", "prev_symbol", "alias_symbol"),
    row("TP53", "Approved", "", "P53"),
    row("KMT2A", "Approved", "MLL", "MLL1|ALL-1"),
    row("KMT2D", "Approved", "MLL2|MLL4", ""),
    row("EGFR", "Entry Withdrawn", "", ""), # withdrawn, excluded
    row("CARS1", "Approved", "CARS", ""),
    row("FOO", "Approved", "SHARED", ""), # SHARED maps to two genes, dropped
    row("BAR", "Approved", "SHARED", ""),
    row("BAZ", "Approved", "TP53", ""), # TP53 is approved, never retired
    row("GENEA", "Approved", "OLD1", ""), # a previous symbol wins over an alias
    row("GENEB", "Approved", "", "OLD1")
  )
  res <- .parse_hgnc_tsv(lines, .get_source("hgnc")$pattern)
  expect_null(res$version)
  expect_identical(
    res$ids,
    c("BAR", "BAZ", "CARS1", "FOO", "GENEA", "GENEB", "KMT2A", "KMT2D", "TP53")
  )
  keys <- sort(names(res$retired), method = "radix")
  expect_identical(
    keys,
    c("ALL-1", "CARS", "MLL", "MLL1", "MLL2", "MLL4", "OLD1", "P53")
  )
  expect_identical(
    unname(res$retired[keys]),
    c("KMT2A", "CARS1", "KMT2A", "KMT2A", "KMT2D", "KMT2D", "GENEA", "TP53")
  )
})

test_that("biobouncer_pull errors for a source without a builder", {
  expect_error(
    biobouncer_pull("ensembl"),
    class = "biobouncer_error_no_builder"
  )
})

test_that("hgnc resolves a dated snapshot url through its builder", {
  # hgnc refreshes through the non-OBO hgnc_tsv builder, which fills the archive
  # date into the download url. The network fetch itself is not exercised here.
  src <- .get_source("hgnc")
  expect_identical(src$cache$builder, "hgnc_tsv")
  url <- .builders[["hgnc_tsv"]]$url(src, NULL)
  expect_true(grepl(src$default_version, url, fixed = TRUE))
  expect_match(url, "\\.txt$")
})

# The OBO parity input shared with the Python suite.
.parity_obo <- c(
  "format-version: 1.2",
  "data-version: releases/2026-01-01",
  "",
  "[Term]",
  "id: GO:0006915",
  "name: apoptotic process",
  "",
  "[Term]",
  "id: GO:0006917",
  "name: obsolete induction of apoptosis",
  "is_obsolete: true",
  "replaced_by: GO:0006915",
  "",
  "[Term]",
  "id: GO:0008150",
  "name: biological_process",
  "alt_id: GO:0000004",
  "",
  "[Term]",
  "id: GO:0000005",
  "name: obsolete term with no replacement",
  "is_obsolete: true",
  "consider: GO:0008150",
  "",
  "[Typedef]",
  "id: part_of",
  "name: part of"
)

# A file:// URL for a local path, on Windows and elsewhere.
.file_url <- function(path) {
  path <- normalizePath(path, winslash = "/")
  paste0("file://", if (startsWith(path, "/")) "" else "/", path)
}

# Point a source's OBO download at a local file for the rest of the test.
.local_obo_url <- function(source_db, url, env = parent.frame()) {
  old <- .load_sources()[[source_db]]$cache$obo_url
  .biobouncer_cache$sources[[source_db]]$cache$obo_url <- url
  withr::defer(
    .biobouncer_cache$sources[[source_db]]$cache$obo_url <- old,
    envir = env
  )
}

test_that(".parse_obo leaves out obsolete terms and fills the retired map", {
  parsed <- .parse_obo(.parity_obo, .get_source("go")$pattern)
  expect_identical(parsed$version, "2026-01-01")
  expect_identical(parsed$ids, c("GO:0006915", "GO:0008150"))
  # The retired format allows an empty successor, so the obsolete term with no
  # replaced_by is kept with none.
  expect_identical(
    parsed$retired,
    c(
      "GO:0000004" = "GO:0008150",
      "GO:0000005" = "",
      "GO:0006917" = "GO:0006915"
    )
  )
})

test_that(".parse_obo maps an alt_id of an obsolete term to its successor", {
  lines <- c(
    "[Term]",
    "id: GO:0000010",
    "is_obsolete: true",
    "replaced_by: GO:0000020",
    "replaced_by: GO:0000030",
    "alt_id: GO:0000011",
    "",
    "[Term]",
    "id: GO:0000040",
    "is_obsolete: true",
    "alt_id: GO:0000041",
    "",
    "[Term]",
    "id: GO:0000020 ! with a comment"
  )
  parsed <- .parse_obo(lines, .get_source("go")$pattern)
  expect_null(parsed$version)
  expect_identical(parsed$ids, "GO:0000020")
  # The first replaced_by wins; the alt_id of a term with no successor is left
  # out.
  expect_identical(
    parsed$retired,
    c(
      "GO:0000010" = "GO:0000020",
      "GO:0000011" = "GO:0000020",
      "GO:0000040" = ""
    )
  )
})

test_that("biobouncer_pull writes the ids and the retired map of an OBO file", {
  d <- withr::local_tempdir()
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = d)
  obo <- file.path(withr::local_tempdir(), "mini.obo")
  writeLines(.parity_obo, obo)
  .local_obo_url("go", .file_url(obo))
  dest <- biobouncer_pull("go", quiet = TRUE)
  expect_identical(basename(dest), "2026-01-01.txt")
  expect_identical(readLines(dest), c("GO:0006915", "GO:0008150"))
  expect_identical(
    readLines(file.path(d, "go", "2026-01-01.retired.tsv")),
    c("GO:0000004\tGO:0008150", "GO:0000005\t", "GO:0006917\tGO:0006915")
  )
  res <- check_id(
    c("GO:0006917", "GO:0000004", "GO:0000005", "GO:0008150"),
    source_db = "go",
    how = "cache",
    version = "2026-01-01"
  )
  expect_identical(res$valid, c(FALSE, FALSE, FALSE, TRUE))
  expect_identical(res$suggestion, c("GO:0006915", "GO:0008150", NA, NA))
})

test_that("biobouncer_pull refuses a download with no identifiers", {
  d <- withr::local_tempdir()
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = d)
  html <- file.path(withr::local_tempdir(), "outage.html")
  writeLines(c("<html>", "<body>Service unavailable</body>", "</html>"), html)
  .local_obo_url("mondo", .file_url(html))
  expect_error(
    biobouncer_pull("mondo", quiet = TRUE),
    regexp = "no identifiers",
    class = "biobouncer_error_remote"
  )
  expect_error(
    biobouncer_pull("mondo", version = "2026-12-01", quiet = TRUE),
    class = "biobouncer_error_remote"
  )
  # Nothing was written, so cache mode still has no snapshot to default to.
  expect_identical(list.files(d, recursive = TRUE), character(0))
  expect_error(
    check_id("MONDO:0005148", "mondo", how = "cache"),
    class = "biobouncer_error_missing_snapshot"
  )
})
