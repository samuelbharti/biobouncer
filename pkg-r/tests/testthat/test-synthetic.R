# The synthetic column generator: correctness, determinism, and fixture parity.

.no_repairable <- c("ec", "hgnc", "hgvs")

.load_column_fixture <- function(source_db) {
  path <- file.path(
    system.file("extdata", "fixtures", "columns", package = "biobouncer"),
    paste0(source_db, ".cases.jsonl")
  )
  lines <- readLines(path, warn = FALSE)
  lines <- lines[nzchar(trimws(lines))]
  lapply(lines, jsonlite::fromJSON, simplifyVector = FALSE)
}

# An expected string field of a fixture row, NA when absent.
.fx_field <- function(row, field) {
  value <- row$expect[[field]]
  if (is.null(value)) NA_character_ else value
}

test_that("synthesize_ids is deterministic", {
  for (s in sources()) {
    expect_identical(synthesize_ids(s), synthesize_ids(s))
  }
})

test_that("synthesize_ids labels are self-consistent with the checker", {
  for (s in sources()) {
    gen <- synthesize_ids(s)
    for (i in seq_len(nrow(gen))) {
      res <- check_id(gen$input[i], source_db = s, how = "pattern")
      expected_cat <- if (isTRUE(res$valid[1])) {
        "valid"
      } else if (is.na(res$valid[1])) {
        "missing"
      } else if (!is.na(res$suggestion[1])) {
        "repairable"
      } else {
        "invalid"
      }
      expect_identical(gen$category[i], expected_cat)
      expect_identical(gen$valid[i], res$valid[1])
      expect_identical(gen$suggestion[i], res$suggestion[1])
      expect_identical(gen$suggestion_kind[i], res$suggestion_kind[1])
      expect_identical(gen$reason[i], res$reason[1])
    }
  }
})

test_that("synthesize_ids covers the expected categories", {
  for (s in sources()) {
    cats <- unique(synthesize_ids(s)$category)
    expect_true(all(c("valid", "invalid", "missing") %in% cats))
    if (s %in% .no_repairable) {
      expect_false("repairable" %in% cats)
    } else {
      expect_true("repairable" %in% cats)
    }
  }
})

test_that("synthesize_ids reproduces the committed fixtures", {
  # The Python generator writes the committed fixtures; R reproduces them
  # element for element. This is the cross-language parity gate.
  for (s in sources()) {
    fx <- .load_column_fixture(s)
    gen <- synthesize_ids(s)
    expect_identical(nrow(gen), length(fx))
    for (i in seq_along(fx)) {
      fi <- fx[[i]]
      inp <- if (is.null(fi$input)) NA_character_ else fi$input
      vld <- if (is.null(fi$expect$valid)) NA else fi$expect$valid
      nrm <- if (is.null(fi$expect$normalized)) {
        NA_character_
      } else {
        fi$expect$normalized
      }
      sug <- if (is.null(fi$expect$suggestion)) {
        NA_character_
      } else {
        fi$expect$suggestion
      }
      expect_identical(gen$input[i], inp)
      expect_identical(gen$category[i], fi$category)
      expect_identical(gen$valid[i], vld)
      expect_identical(gen$normalized[i], nrm)
      expect_identical(gen$suggestion[i], sug)
      expect_identical(
        gen$suggestion_kind[i],
        .fx_field(fi, "suggestion_kind")
      )
      expect_identical(gen$reason[i], .fx_field(fi, "reason"))
    }
  }
})

test_that("synthesize_ids rejects an unknown source", {
  expect_error(
    synthesize_ids("not_a_source"),
    class = "biobouncer_error_unknown_source"
  )
})

.cache_sources <- function() {
  info <- source_info()
  info$key[grepl("cache", info$modes)]
}

.load_cache_column_fixture <- function(source_db) {
  path <- file.path(
    system.file("extdata", "fixtures", "columns", package = "biobouncer"),
    paste0(source_db, ".cache.jsonl")
  )
  lines <- readLines(path, warn = FALSE)
  lines <- lines[nzchar(trimws(lines))]
  lapply(lines, jsonlite::fromJSON, simplifyVector = FALSE)
}

test_that("synthesize_ids cache columns cover all four categories", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  for (s in .cache_sources()) {
    cats <- sort(unique(synthesize_ids(s, how = "cache")$category))
    expect_identical(cats, c("invalid", "missing", "repairable", "valid"))
  }
})

test_that("synthesize_ids reproduces the committed cache fixtures", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  for (s in .cache_sources()) {
    fx <- .load_cache_column_fixture(s)
    gen <- synthesize_ids(s, how = "cache", version = "sample")
    expect_identical(nrow(gen), length(fx))
    for (i in seq_along(fx)) {
      fi <- fx[[i]]
      inp <- if (is.null(fi$input)) NA_character_ else fi$input
      vld <- if (is.null(fi$expect$valid)) NA else fi$expect$valid
      sug <- if (is.null(fi$expect$suggestion)) {
        NA_character_
      } else {
        fi$expect$suggestion
      }
      expect_identical(gen$input[i], inp)
      expect_identical(gen$category[i], fi$category)
      expect_identical(gen$valid[i], vld)
      expect_identical(gen$suggestion[i], sug)
      expect_identical(
        gen$suggestion_kind[i],
        .fx_field(fi, "suggestion_kind")
      )
      expect_identical(gen$reason[i], .fx_field(fi, "reason"))
    }
  }
})

test_that("synthesize_ids never exceeds a count", {
  none <- synthesize_ids(
    "mondo",
    n_valid = 0,
    n_repairable = 0,
    n_invalid = 0,
    missing = 0
  )
  expect_identical(nrow(none), 0L)
  expect_identical(
    names(none),
    c(
      "input",
      "category",
      "valid",
      "normalized",
      "suggestion",
      "suggestion_kind",
      "reason"
    )
  )
  one <- synthesize_ids(
    "mondo",
    n_valid = 1,
    n_repairable = 0,
    n_invalid = 0,
    missing = 0
  )
  expect_identical(one$category, "valid")
  # Missing cells are not deduplicated, so missing = 3 gives three of them.
  expect_identical(
    sum(synthesize_ids("mondo", missing = 3)$category == "missing"),
    3L
  )
})

test_that("synthesize_ids rejects bad counts and online modes", {
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      stop("synthesize_ids has to stay offline")
    }
  )
  for (bad in list(-1, 1.5, NA, c(1, 2), "2", Inf, TRUE, NULL)) {
    expect_error(
      synthesize_ids("mondo", n_valid = bad),
      class = "biobouncer_error_invalid_argument"
    )
  }
  expect_error(
    synthesize_ids("mondo", missing = -1),
    class = "biobouncer_error_invalid_argument"
  )
  for (how in list(
    "remote",
    "existence",
    "bogus",
    NA_character_,
    c("pattern", "cache")
  )) {
    expect_error(
      synthesize_ids("mondo", how = how),
      class = "biobouncer_error_invalid_mode"
    )
  }
})
