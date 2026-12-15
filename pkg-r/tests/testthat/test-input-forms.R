# Input forms beyond the canonical id: surrounding whitespace, CURIE and IRI
# spellings, versioned and isoform ids, and one-letter HGVS protein changes. The
# shared test cases check each form once; these tests cover whole columns and
# the R-only paths.

test_that("a column of mixed forms keeps its order and length", {
  x <- c(
    "MONDO:0005148",
    " MONDO:0005148",
    NA,
    "MONDO_0005148",
    "https://identifiers.org/mondo:0005148",
    "   ",
    "",
    "MONDO:0005148\u200b"
  )
  res <- check_id(x, "mondo")
  expect_identical(res$input, x)
  expect_identical(
    res$valid,
    c(TRUE, FALSE, NA, FALSE, FALSE, FALSE, FALSE, FALSE)
  )
  expect_identical(
    res$suggestion,
    c(NA, "MONDO:0005148", NA, "MONDO:0005148", "MONDO:0005148", NA, NA, NA)
  )
  expect_identical(
    repair_id(x, "mondo"),
    c(
      "MONDO:0005148",
      "MONDO:0005148",
      NA,
      "MONDO:0005148",
      "MONDO:0005148",
      "   ",
      "",
      "MONDO:0005148\u200b"
    )
  )
})

test_that("every listed whitespace character is trimmed", {
  for (code in .whitespace_codes) {
    padded <- paste0(intToUtf8(code), "MONDO:0005148", intToUtf8(code))
    res <- check_id(padded, "mondo")
    expect_false(res$valid, info = sprintf("U+%04X", code))
    expect_identical(
      res$suggestion,
      "MONDO:0005148",
      info = sprintf("U+%04X", code)
    )
  }
  expect_length(.whitespace_codes, 26L)
})

test_that("one-letter HGVS protein changes normalize to three-letter codes", {
  x <- c("NP_000537.3:p.R175H", "NP_003997.1:p.W26*", "NP_003997.1:p.Trp26Ter")
  res <- check_id(x, "hgvs")
  expect_identical(res$valid, rep(TRUE, 3))
  expect_identical(
    res$normalized,
    c(
      "NP_000537.3:p.Arg175His",
      "NP_003997.1:p.Trp26Ter",
      "NP_003997.1:p.Trp26Ter"
    )
  )
})

test_that("cache mode looks up the base id and keeps the form given", {
  d <- withr::local_tempdir()
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = d)
  # A pulled snapshot for a source with a base_id rule is simulated by giving
  # check_id a temporary source definition through the registry cache.
  src <- .get_source("go")
  src$base_id <- list(strip = "-[0-9]+$")
  src$pattern <- paste0(src$pattern, "(?:-[0-9]+)?")
  old <- .load_sources()[["go"]]
  .biobouncer_cache$sources[["go"]] <- src
  withr::defer(.biobouncer_cache$sources[["go"]] <- old)
  res <- check_id(
    c("GO:0006915-2", "GO:0006917-2"),
    "go",
    how = "cache",
    version = "sample"
  )
  expect_identical(res$valid, c(TRUE, FALSE))
  expect_identical(res$normalized, c("GO:0006915-2", NA))
  # A retired base suggests its successor without the suffix.
  expect_identical(res$suggestion, c(NA, "GO:0006915"))
  expect_identical(res$suggestion_kind, c(NA, "replaced"))
})

test_that("remote mode looks up the base id of an isoform", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  seen <- character(0)
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      seen <<- c(seen, url)
      list(
        status = 200,
        body = list(
          primaryAccession = "P04637",
          entryType = "UniProtKB reviewed (Swiss-Prot)"
        )
      )
    }
  )
  res <- check_id(c("P04637-2", "P04637"), "uniprot", how = "remote")
  expect_identical(res$valid, c(TRUE, TRUE))
  expect_identical(res$normalized, c("P04637-2", "P04637"))
  # Both inputs share one base id, so one request answers both.
  expect_identical(seen, "https://rest.uniprot.org/uniprotkb/P04637.json")
})

test_that("a Mutalyzer reference retrieval failure is never cached", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  calls <- 0L
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      calls <<- calls + 1L
      list(
        status = 422,
        body = list(custom = list(errors = list(list(code = "ERETR"))))
      )
    }
  )
  id <- "NM_000546.6:c.743G>A"
  expect_error(
    check_id(id, "hgvs", how = "remote"),
    "could not retrieve the reference",
    class = "biobouncer_error_remote"
  )
  res <- check_id(id, "hgvs", how = "remote", on_error = "indeterminate")
  expect_true(is.na(res$valid))
  expect_match(res$error, "ERETR", fixed = TRUE)
  expect_identical(calls, 2L)
  expect_length(
    list.files(biobouncer_cache_dir(), recursive = TRUE),
    0L
  )
})

test_that("any other Mutalyzer 422 is an invalid variant", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      list(
        status = 422,
        body = list(
          custom = list(errors = list(list(code = "ESEQUENCEMISMATCH")))
        )
      )
    }
  )
  expect_false(check_id("NM_000546.6:c.743G>A", "hgvs", how = "remote")$valid)
})
