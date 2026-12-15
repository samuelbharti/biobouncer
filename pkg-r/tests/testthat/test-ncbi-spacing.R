# NCBI request spacing: three requests a second, or ten for an E-utilities
# request that carries the API key. Other hosts are not spaced.

test_that("NCBI hosts are spaced and other hosts are not", {
  expect_equal(.min_interval_for("eutils.ncbi.nlm.nih.gov"), 1 / 3)
  expect_equal(.min_interval_for("api.ncbi.nlm.nih.gov"), 1 / 3)
  expect_equal(.min_interval_for("ncbi.nlm.nih.gov"), 1 / 3)
  expect_identical(.min_interval_for("notncbi.nlm.nih.gov"), 0)
  expect_identical(.min_interval_for("www.ebi.ac.uk"), 0)
})

test_that("the key raises the rate for E-utilities only", {
  expect_equal(.min_interval_for("eutils.ncbi.nlm.nih.gov", keyed = TRUE), 0.1)
  # The dbSNP Variation API does not read the key, so it stays at three.
  expect_equal(.min_interval_for("api.ncbi.nlm.nih.gov", keyed = TRUE), 1 / 3)
})

test_that("the host and the key are read from the URL", {
  expect_identical(
    .url_host(
      "https://EUTILS.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=x"
    ),
    "eutils.ncbi.nlm.nih.gov"
  )
  expect_identical(.url_host("https://user@host.org:8080/path"), "host.org")
  expect_identical(.url_host("not a url"), "")
  expect_true(.carries_api_key("https://e.org/x?db=a&api_key=k"))
  expect_false(.carries_api_key("https://e.org/x?db=a&api_key="))
  expect_false(.carries_api_key("https://e.org/x?db=a"))
  expect_false(.carries_api_key("https://e.org/x?my_api_key=k"))
})

test_that(".rate_limit waits out the interval per host", {
  old <- .biobouncer_cache$rate_last
  .biobouncer_cache$rate_last <- NULL
  withr::defer(.biobouncer_cache$rate_last <- old)
  waits <- numeric(0)
  sleep <- function(s) waits <<- c(waits, s)

  .rate_limit("https://www.ebi.ac.uk/ols4/api/x", sleep = sleep)
  .rate_limit("https://www.ebi.ac.uk/ols4/api/y", sleep = sleep)
  expect_length(waits, 0)

  url <- "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=x"
  .rate_limit(url, sleep = sleep)
  expect_length(waits, 0)
  .rate_limit(url, sleep = sleep)
  expect_length(waits, 1)
  expect_gt(waits[1], 0.2)
  expect_lte(waits[1], 1 / 3)

  keyed <- paste0(url, "&api_key=k")
  .rate_limit(keyed, sleep = sleep)
  expect_length(waits, 2)
  expect_lte(waits[2], 0.1)
})

test_that("the dbSNP URL never carries the key", {
  withr::local_envvar(NCBI_API_KEY = "secret")
  resolver <- .remote_resolvers[["dbsnp"]]
  url <- resolver$url(.get_source("dbsnp"), "rs7412")
  expect_false(grepl("api_key", url, fixed = TRUE))
  refseq <- .remote_resolvers[["refseq"]]$url(
    .get_source("refseq"),
    "NM_000546.6"
  )
  expect_true(.carries_api_key(refseq))
})
