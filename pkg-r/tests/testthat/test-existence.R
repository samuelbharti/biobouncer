# Existence mode: answer from a snapshot when one is available for the version,
# otherwise fall back to remote. These tests set a transport that errors when it
# should not be reached, so the chosen path is unambiguous.

.forbid_network <- function(url, timeout) {
  stop("existence mode reached the network")
}

.stub_mondo_present <- function(url, timeout) {
  id <- sub(".*obo_id=", "", url)
  if (id == "MONDO:0005148") {
    list(status = 200, body = list(page = list(totalElements = 1)))
  } else {
    list(status = 404, body = NULL)
  }
}

test_that("existence answers from a snapshot when the version is available", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .forbid_network)

  res <- check_id(
    c("MONDO:0005148", "MONDO:9999999", "mondo:5148"),
    source_db = "mondo",
    how = "existence",
    version = "sample"
  )
  expect_identical(res$valid, c(TRUE, FALSE, FALSE))
  expect_identical(
    res$normalized,
    c("MONDO:0005148", NA_character_, NA_character_)
  )
  expect_identical(
    res$suggestion,
    c(NA_character_, NA_character_, "MONDO:0005148")
  )
  expect_identical(res$how, rep("cache", 3))
  expect_identical(res$version, rep("sample", 3))
})

test_that("existence never uses the sample without asking", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .stub_mondo_present)

  # Only the bundled sample is installed for mondo, so existence goes remote.
  res <- check_id(
    c("MONDO:0005148", "MONDO:9999999"),
    source_db = "mondo",
    how = "existence"
  )
  expect_identical(res$valid, c(TRUE, FALSE))
  expect_identical(res$how, rep("remote", 2))
  expect_true(all(nzchar(res$version)))
  expect_false(any(res$version == "sample"))
})

test_that("existence with a missing named version raises", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .forbid_network)

  # A named version that is not installed raises like cache mode; it never
  # checks remotely in its place.
  expect_error(
    check_id(
      "MONDO:0005148",
      source_db = "mondo",
      how = "existence",
      version = "2099-01-01"
    ),
    regexp = "2099-01-01",
    class = "biobouncer_error_missing_snapshot"
  )
})

test_that("existence uses the pinned snapshot without a version", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .forbid_network)
  # hgnc pins default_version 2026-07-07, which ships with the package.
  res <- check_id("TP53", source_db = "hgnc", how = "existence")
  expect_true(res$valid)
  expect_identical(res$how, "cache")
  expect_identical(res$version, "2026-07-07")
})

test_that("existence uses the newest pulled snapshot", {
  d <- withr::local_tempdir()
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = d)
  withr::local_options(biobouncer.remote_transport = .forbid_network)
  dir.create(file.path(d, "mondo"))
  for (v in c("2026-01-01", "2026-02-01")) {
    writeLines("MONDO:0005148", file.path(d, "mondo", paste0(v, ".txt")))
  }
  res <- check_id("MONDO:0005148", source_db = "mondo", how = "existence")
  expect_true(res$valid)
  expect_identical(res$how, "cache")
  expect_identical(res$version, "2026-02-01")
})

test_that("a report records the mode existence used", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .forbid_network)
  rep <- report_id(
    "MONDO:0005148",
    "mondo",
    how = "existence",
    version = "sample"
  )
  expect_identical(rep$how, "cache")
  out <- paste(capture.output(print(rep)), collapse = "\n")
  expect_match(out, "(cache mode)", fixed = TRUE)
})

test_that("existence uses remote for a source that has no snapshot", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      acc <- sub(".*uniprotkb/([^.?/]+).*", "\\1", url)
      if (acc == "P01308") {
        list(
          status = 200,
          body = list(entryType = "UniProtKB reviewed (Swiss-Prot)")
        )
      } else {
        list(status = 404, body = NULL)
      }
    }
  )

  res <- check_id("P01308", source_db = "uniprot", how = "existence")
  expect_true(res$valid)
  expect_identical(res$how, "remote")
})

test_that("existence degrades to pattern for a pattern-only source", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .forbid_network)
  # cosmic is pattern-only: no snapshot and no resolver, so existence degrades to
  # a shape check instead of aborting. No network is touched.
  res <- check_id(
    c("COSM476", "nonsense"),
    source_db = "cosmic",
    how = "existence"
  )
  expect_identical(res$valid, c(TRUE, FALSE))
  expect_identical(res$how, rep("pattern", 2))
  expect_true(is.na(res$version[1]))
})
