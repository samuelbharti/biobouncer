# Adapter messages name the suggestion, and every adapter takes on_error and
# refresh. An id whose remote check could not complete fails in every adapter,
# so an unchecked value never passes.

.adapter_mixed <- function(url, timeout) {
  if (grepl("obo_id=MONDO:0005148", url, fixed = TRUE)) {
    list(status = 200, body = list(page = list(totalElements = 1)))
  } else {
    cli::cli_abort("connection refused", class = "biobouncer_error_remote")
  }
}

test_that("check_valid_id names the value and its suggestion", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  expect_identical(
    check_valid_id("MLL", "hgnc", how = "cache", version = "sample"),
    "'MLL' is not a valid hgnc id; did you mean KMT2A?"
  )
  expect_identical(
    check_valid_id("NOTAGENEZZZ", "hgnc", how = "cache", version = "sample"),
    "'NOTAGENEZZZ' is not a valid hgnc id"
  )
})

test_that("check_valid_id joins several failures and counts the rest", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  msg <- check_valid_id(
    c("MLL", "TP53", "NOTAGENEZZZ", "MLL"),
    "hgnc",
    how = "cache",
    version = "sample"
  )
  expect_identical(
    msg,
    paste(
      "'MLL' is not a valid hgnc id; did you mean KMT2A?",
      "'NOTAGENEZZZ' is not a valid hgnc id"
    )
  )
  many <- check_valid_id(
    c("a!", "b!", "c!", "d!", "e!", "a!"),
    "mondo"
  )
  expect_identical(
    many,
    paste(
      "'a!' is not a valid mondo id.",
      "'b!' is not a valid mondo id.",
      "'c!' is not a valid mondo id.",
      "2 more ids failed"
    )
  )
})

test_that("assert_valid_id reports the adapter message", {
  expect_error(
    assert_valid_id("mondo:5148", "mondo"),
    "'mondo:5148' is not a valid mondo id (did you mean MONDO:0005148?).",
    fixed = TRUE
  )
})

test_that("an indeterminate value fails every adapter", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .adapter_mixed)
  ids <- c("MONDO:0005148", "MONDO:0000001")
  args <- list(source_db = "mondo", how = "remote", on_error = "indeterminate")

  verdicts <- do.call(is_valid_id, c(list(ids), args))
  expect_identical(verdicts, c(TRUE, NA))

  msg <- do.call(check_valid_id, c(list(ids), args))
  expect_match(
    msg,
    "^'MONDO:0000001' could not be checked against mondo: connection refused"
  )
  expect_false(do.call(test_valid_id, c(list(ids), args)))
  expect_error(do.call(assert_valid_id, c(list(ids), args)), "could not be")
  expect_identical(do.call(id_predicate, args)(ids), c(TRUE, FALSE))
  expect_match(
    do.call(sv_biobouncer, args)("MONDO:0000001"),
    "could not be checked against mondo"
  )
})

test_that("the adapters raise a remote failure under the default on_error", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .adapter_mixed)
  expect_error(
    is_valid_id("MONDO:0000001", "mondo", how = "remote"),
    class = "biobouncer_error_remote"
  )
  expect_error(
    check_valid_id("MONDO:0000001", "mondo", how = "remote"),
    class = "biobouncer_error_remote"
  )
  expect_error(
    id_predicate("mondo", how = "remote")("MONDO:0000001"),
    class = "biobouncer_error_remote"
  )
})

test_that("is_valid_id and the adapters pass refresh through", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  calls <- 0L
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      calls <<- calls + 1L
      list(status = 200, body = list(page = list(totalElements = 1)))
    }
  )
  expect_true(is_valid_id("MONDO:0005148", "mondo", how = "remote"))
  expect_true(is_valid_id("MONDO:0005148", "mondo", how = "remote"))
  # The second call is a cache hit.
  expect_identical(calls, 1L)
  expect_true(
    is_valid_id("MONDO:0005148", "mondo", how = "remote", refresh = TRUE)
  )
  expect_true(
    test_valid_id("MONDO:0005148", "mondo", how = "remote", refresh = TRUE)
  )
  expect_true(
    id_predicate("mondo", how = "remote", refresh = TRUE)("MONDO:0005148")
  )
  expect_null(
    sv_biobouncer("mondo", how = "remote", refresh = TRUE)("MONDO:0005148")
  )
  expect_identical(calls, 5L)
})

test_that("sv_biobouncer passes an empty input", {
  rule <- sv_biobouncer("mondo")
  expect_null(rule(NULL))
  expect_null(rule(character(0)))
  expect_null(rule(NA))
  expect_null(rule(NA_character_))
  expect_null(rule(""))
  expect_null(rule(c("", NA)))
})

test_that("sv_biobouncer checks each element and skips empty ones", {
  rule <- sv_biobouncer("mondo")
  expect_null(rule(c("MONDO:0005148", "", NA, "MONDO:0018076")))
  # The message names the first value that fails.
  expect_identical(
    rule(c("MONDO:0005148", "", "mondo:5148", "nope")),
    "'mondo:5148' is not a valid mondo id; did you mean MONDO:0005148?"
  )
})

test_that("sv_biobouncer fails a value of only spaces", {
  rule <- sv_biobouncer("mondo")
  expect_identical(rule("   "), "'   ' is not a valid mondo id")
  expect_identical(
    rule(" MONDO:0005148 "),
    "' MONDO:0005148 ' is not a valid mondo id; did you mean MONDO:0005148?"
  )
})

test_that("sv_biobouncer uses a fixed message in place of the generated one", {
  rule <- sv_biobouncer("mondo", message = "bad id")
  expect_identical(rule(c("MONDO:0005148", "nope")), "bad id")
  expect_null(rule(""))
})
