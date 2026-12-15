test_that("check_id returns a tibble with the documented columns", {
  res <- check_id("MONDO:0005148", source_db = "mondo")
  expect_s3_class(res, "tbl_df")
  expect_identical(
    names(res),
    c(
      "input",
      "valid",
      "normalized",
      "suggestion",
      "suggestion_kind",
      "reason",
      "source_db",
      "version",
      "species",
      "how",
      "error"
    )
  )
})

test_that("empty input yields a zero-row result with the right columns", {
  res <- check_id(character(0), source_db = "mondo")
  expect_identical(nrow(res), 0L)
  expect_identical(ncol(res), 11L)
})

test_that("NA input yields an NA verdict and no normalized or suggestion", {
  res <- check_id(NA_character_, source_db = "mondo")
  expect_true(is.na(res$valid))
  expect_true(is.na(res$normalized))
  expect_true(is.na(res$suggestion))
})

test_that("non-character input is coerced", {
  res <- check_id(factor("MONDO:0005148"), source_db = "mondo")
  expect_true(res$valid)
})

test_that("argument validation rejects bad types", {
  expect_error(check_id(list("a"), source_db = "mondo"))
  expect_error(check_id("x", source_db = c("mondo", "efo")))
  expect_error(check_id("x", source_db = 1))
})

test_that("mode and source errors carry a condition class", {
  expect_error(
    check_id("x", source_db = "mondo", how = "bogus"),
    class = "biobouncer_error_invalid_mode"
  )
  expect_error(
    check_id("x", source_db = "not_a_source"),
    class = "biobouncer_error_unknown_source"
  )
})

test_that("source_info returns a tibble of metadata", {
  info <- source_info()
  expect_s3_class(info, "tbl_df")
  expect_true(all(
    c("key", "name", "example", "modes", "species_aware", "version_aware") %in%
      names(info)
  ))
  expect_true("mondo" %in% info$key)
  expect_true(info$species_aware[info$key == "ensembl"])
  expect_false(info$species_aware[info$key == "mondo"])
  expect_equal(info$example[info$key == "mondo"], "MONDO:0005148")
  expect_equal(info$modes[info$key == "mondo"], "pattern, cache, remote")
  expect_equal(info$modes[info$key == "drugbank"], "pattern")
  # hgnc supports pattern, cache (a bundled snapshot), and remote (genenames).
  expect_equal(info$modes[info$key == "hgnc"], "pattern, cache, remote")
})

test_that("every source example is valid in pattern mode", {
  info <- source_info()
  expect_false(anyNA(info$example))
  for (i in seq_len(nrow(info))) {
    expect_true(
      is_valid_id(info$example[i], info$key[i]),
      info = paste("example for", info$key[i], "should be valid")
    )
  }
})

test_that("TRUE and FALSE are refused, and an all-NA logical is missing", {
  # Python and JS refuse booleans too.
  expect_error(
    check_id(c(TRUE, NA), source_db = "mondo"),
    class = "biobouncer_error_invalid_argument"
  )
  expect_identical(check_id(NA, source_db = "mondo")$valid, NA)
})

test_that("a whole-number double is checked in full and NaN is missing", {
  res <- check_id(
    c(9606, 100000, 1e6, 2.5, -0, NaN, NA),
    source_db = "ncbitaxon"
  )
  expect_identical(
    res$input,
    c("9606", "100000", "1000000", "2.5", "0", NA, NA)
  )
  expect_identical(is.na(res$valid), c(rep(FALSE, 5), TRUE, TRUE))
  # The written-out form gets the same suggestion as the string would.
  expect_identical(
    check_id(100000, source_db = "ncbitaxon")$suggestion,
    check_id("100000", source_db = "ncbitaxon")$suggestion
  )
  expect_identical(check_id(100000L, source_db = "ncbitaxon")$input, "100000")
})
