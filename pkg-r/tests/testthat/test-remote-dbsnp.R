# Offline tests for dbsnp remote mode. Existence and merge handling are checked
# against the NCBI RefSNP API. Responses come from a stub set in the
# biobouncer.remote_transport option.

.merged_body <- list(merged_snapshot_data = list(merged_into = list("7412")))
.primary_body <- list(primary_snapshot_data = list())
.withdrawn_body <- list(withdrawn_snapshot_data = list(withdrawn_time = "2016"))

.stub_dbsnp <- function(status, body = NULL) {
  function(url, timeout) list(status = status, body = body)
}

test_that("the url strips the rs prefix", {
  resolver <- .remote_resolvers$dbsnp
  url <- resolver$url(NULL, "rs7412")
  expect_true(endsWith(url, "/refsnp/7412"))
})

test_that("a current rsID is valid", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = .stub_dbsnp(200, .primary_body)
  )
  res <- check_id("rs7412", "dbsnp", how = "remote")
  expect_true(res$valid)
  expect_identical(res$normalized, "rs7412")
  expect_true(is.na(res$suggestion))
})

test_that("a merged rsID is invalid and suggests the primary id", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = .stub_dbsnp(200, .merged_body)
  )
  res <- check_id("rs3200542", "dbsnp", how = "remote")
  expect_false(res$valid)
  expect_identical(res$suggestion, "rs7412")
})

test_that("an absent rsID is invalid", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .stub_dbsnp(404))
  res <- check_id("rs999999999999", "dbsnp", how = "remote")
  expect_false(res$valid)
  expect_true(is.na(res$suggestion))
})

test_that("a malformed id skips the network", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      stop("a malformed id reached the network")
    }
  )
  res <- check_id("ss12345", "dbsnp", how = "remote")
  expect_false(res$valid)
  expect_true(is.na(res$suggestion))
})

test_that("an unexpected status raises and is not cached", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .stub_dbsnp(500))
  expect_error(
    check_id("rs7412", "dbsnp", how = "remote"),
    class = "biobouncer_error_remote"
  )
  expect_false(file.exists(.remote_cache_path("dbsnp", "refsnp", "rs7412")))
})

test_that("a merge round-trips through the cache", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = .stub_dbsnp(200, .merged_body)
  )
  expect_identical(
    check_id("rs3200542", "dbsnp", how = "remote")$suggestion,
    "rs7412"
  )
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      stop("network should not be called on a cache hit")
    }
  )
  expect_identical(
    check_id("rs3200542", "dbsnp", how = "remote")$suggestion,
    "rs7412"
  )
})

test_that("a withdrawn rsID is invalid with no suggestion", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = .stub_dbsnp(200, .withdrawn_body)
  )
  res <- check_id("rs2000023", "dbsnp", how = "remote")
  expect_false(res$valid)
  expect_true(is.na(res$normalized))
  expect_true(is.na(res$suggestion))
  # The cache keeps a marker of the withdrawn block, so the verdict holds.
  path <- .remote_cache_path("dbsnp", "refsnp", "rs2000023")
  record <- jsonlite::fromJSON(path, simplifyVector = FALSE)
  expect_identical(names(record$body), "withdrawn_snapshot_data")
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      stop("network should not be called on a cache hit")
    }
  )
  expect_false(check_id("rs2000023", "dbsnp", how = "remote")$valid)
})

test_that("a primary record round-trips through the cache", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = .stub_dbsnp(200, .primary_body)
  )
  expect_true(check_id("rs7412", "dbsnp", how = "remote")$valid)
  path <- .remote_cache_path("dbsnp", "refsnp", "rs7412")
  record <- jsonlite::fromJSON(path, simplifyVector = FALSE)
  expect_identical(names(record$body), "primary_snapshot_data")
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      stop("network should not be called on a cache hit")
    }
  )
  expect_true(check_id("rs7412", "dbsnp", how = "remote")$valid)
})
