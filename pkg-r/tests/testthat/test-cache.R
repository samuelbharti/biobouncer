test_that("cache mode checks existence against the bundled sample", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())

  res <- check_id(
    c("MONDO:0005148", "MONDO:9999999", "mondo:5148"),
    source_db = "mondo",
    how = "cache",
    version = "sample"
  )
  expect_identical(res$valid, c(TRUE, FALSE, FALSE))
  expect_identical(res$normalized[1], "MONDO:0005148")
  expect_identical(res$suggestion[3], "MONDO:0005148")
  expect_identical(res$how, rep("cache", 3))
  expect_identical(res$version, rep("sample", 3))
})

test_that("a well-formed but absent suggestion is not offered in cache mode", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  # mondo:9999999 suggests MONDO:9999999, which is not in the sample snapshot.
  res <- check_id(
    "mondo:9999999",
    source_db = "mondo",
    how = "cache",
    version = "sample"
  )
  expect_false(res$valid)
  expect_true(is.na(res$suggestion))
})

test_that("cache mode defaults to the latest installed snapshot", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  # With no version, cache mode uses the latest installed snapshot instead of
  # forcing a magic version = "sample". The bundled sample is the only one here.
  res <- check_id("MONDO:0005148", source_db = "mondo", how = "cache")
  expect_true(res$valid)
  expect_identical(res$version, "sample")
})

test_that("cache default prefers the source's pinned default_version", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  # hgnc pins default_version; the default resolves to it, not the sample.
  res <- check_id("TP53", source_db = "hgnc", how = "cache")
  expect_true(res$valid)
  expect_identical(res$version, "2026-07-07")
})

test_that("a defaulted cache check resolves to a newly bundled snapshot", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  # doid now ships a bundled sample snapshot, so a defaulted cache check
  # resolves to it instead of erroring.
  res <- check_id("DOID:9352", source_db = "doid", how = "cache")
  expect_true(res$valid)
  expect_identical(res$version, "sample")
})

test_that("a missing snapshot is an actionable error", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  expect_error(
    check_id(
      "MONDO:0005148",
      source_db = "mondo",
      how = "cache",
      version = "2099-01"
    ),
    class = "biobouncer_error_missing_snapshot"
  )
})

test_that("a traversal version is refused, not read", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  for (bad in c("../../etc/passwd", "..\\..\\secret", "a/b", "sub/../x", "")) {
    expect_error(
      check_id(
        "MONDO:0005148",
        source_db = "mondo",
        how = "cache",
        version = bad
      ),
      class = "biobouncer_error_invalid_version"
    )
  }
  expect_error(
    biobouncer_pull("mondo", version = "../../evil"),
    class = "biobouncer_error_invalid_version"
  )
})

test_that("biobouncer_cache_dir honours the environment override", {
  d <- withr::local_tempdir()
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = d)
  expect_identical(biobouncer_cache_dir(), d)
})

test_that("biobouncer_snapshots lists the bundled samples", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  snaps <- biobouncer_snapshots()
  expect_s3_class(snaps, "tbl_df")
  expect_true(all(
    c("source", "version", "n_ids", "location") %in% names(snaps)
  ))
  mondo_sample <- snaps[snaps$source == "mondo" & snaps$version == "sample", ]
  expect_identical(nrow(mondo_sample), 1L)
  expect_gt(mondo_sample$n_ids, 0L)
  expect_identical(mondo_sample$location, "bundled")
})

test_that("biobouncer_snapshots lists the new obo samples", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  snaps <- biobouncer_snapshots()
  bundled <- snaps$source[
    snaps$version == "sample" & snaps$location == "bundled"
  ]
  expect_true(all(
    c("bto", "cl", "doid", "hp", "mp", "pato", "so", "uberon") %in% bundled
  ))
})

test_that("cache mode checks each distinct input once, in input order", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  x <- rep(c("TP53", "TP52", NA, "mll"), 3)
  res <- check_id(x, source_db = "hgnc", how = "cache", version = "sample")
  expect_identical(res$input, x)
  expect_identical(res$valid, rep(c(TRUE, FALSE, NA, FALSE), 3))
  expect_identical(res$normalized, rep(c("TP53", NA, NA, NA), 3))
  expect_identical(res$suggestion, rep(c(NA, "TP53", NA, "KMT2A"), 3))
})

test_that("cache suggestions follow the retired, fix, case, fuzzy order", {
  src <- .get_source("hgnc") # case_insensitive, fuzzy distance 2
  ids <- c("TP53", "KMT2A", "KMT2D", "ABD")
  retired <- c(
    TP54 = "", # retired with no successor
    MLL = "KMT2A",
    Mll = "KMT2A",
    ABC = "KMT2A",
    abc = "KMT2D"
  )
  out <- .cache_suggestions(
    src,
    c("TP54", "mll", "Abc", "TP52"),
    rep(TRUE, 4),
    ids,
    retired
  )
  # TP54 is retired with no successor, so it gets none, not the fuzzy TP53.
  # mll matches MLL and Mll ignoring case, and both point to KMT2A.
  # Abc matches ABC and abc, which disagree, so fuzzy matching decides.
  expect_identical(out, c(NA, "KMT2A", "ABD", "TP53"))
})

test_that("the default cache version is the newest in natural order", {
  d <- withr::local_tempdir()
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = d)
  dir.create(file.path(d, "doid"))
  for (v in c("3.9.0", "3.10.0")) {
    writeLines("DOID:9352", file.path(d, "doid", paste0(v, ".txt")))
  }
  expect_identical(
    .default_cache_version("doid", .get_source("doid")),
    "3.10.0"
  )
  expect_identical(.newest_version(c("2026-07-07", "2026-01-01")), "2026-07-07")
  expect_identical(.newest_version(c("2026-01-01", "2026-07-07")), "2026-07-07")
  expect_identical(.newest_version(c("v2", "v10", "v9")), "v10")
  # A numeric tie falls back to plain code-point order.
  expect_identical(.newest_version(c("7", "07")), "7")
})

test_that("cache mode on a source with no builder says it is not available", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  err <- tryCatch(
    check_id("COSM476", "cosmic", how = "cache"),
    error = identity
  )
  expect_s3_class(err, "biobouncer_error_missing_version")
  expect_match(conditionMessage(err), "not available")
  expect_no_match(conditionMessage(err), "biobouncer_pull")
  err <- tryCatch(
    check_id("COSM476", "cosmic", how = "cache", version = "2026-01-01"),
    error = identity
  )
  expect_s3_class(err, "biobouncer_error_missing_snapshot")
  expect_match(conditionMessage(err), "not available")
  # A source with a builder still points to biobouncer_pull, key quoted.
  err <- tryCatch(
    check_id("MONDO:0005148", "mondo", how = "cache", version = "2099-01"),
    error = identity
  )
  expect_s3_class(err, "biobouncer_error_missing_snapshot")
  expect_match(conditionMessage(err), 'biobouncer_pull("mondo")', fixed = TRUE)
})

test_that(".atomic_write_lines raises when the rename and the copy both fail", {
  d <- withr::local_tempdir()
  path <- file.path(d, "ids.txt")
  expect_error(
    .atomic_write_lines(
      "A",
      path,
      rename = function(...) FALSE,
      copy = function(...) FALSE
    ),
    class = "biobouncer_error_write"
  )
  # Nothing is left behind, not even the temporary file.
  expect_identical(list.files(d), character(0))
  # When only the rename fails, the copy completes the write.
  .atomic_write_lines("B", path, rename = function(...) FALSE)
  expect_identical(readLines(path), "B")
  expect_identical(list.files(d), "ids.txt")
})
