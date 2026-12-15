# The check for one shared test case, used by both the offline and remote
# runners. The case format is described in shared/corpus/README.md.

# The language-neutral names a case uses for an expected error or warning, and
# the R condition class each one maps to.
.corpus_errors <- c(
  unknown_species = "biobouncer_error_unknown_species",
  missing_snapshot = "biobouncer_error_missing_snapshot",
  remote_error = "biobouncer_error_remote"
)
.corpus_warnings <- c(species_ignored = "biobouncer_warning_species_ignored")

.corpus_cases <- function(dir) {
  files <- sort(list.files(dir, pattern = "\\.jsonl$", full.names = TRUE))
  cases <- list()
  for (f in files) {
    lines <- readLines(f, warn = FALSE, encoding = "UTF-8")
    lines <- lines[nzchar(trimws(lines))]
    for (line in lines) {
      cases[[length(cases) + 1L]] <- jsonlite::fromJSON(
        line,
        simplifyVector = FALSE
      )
    }
  }
  cases
}

.or_na <- function(x, na = NA_character_) {
  if (is.null(x)) na else x
}

# Check one shared test case in its own empty cache directory, so it sees only
# the snapshots bundled with the package. expect$raises names an error the call
# raises in place of returning. expect$warning names a warning the call gives
# exactly once; with none named, the call gives no species warning. how,
# species, and version in expect are compared with the result when present.
# suggestion_kind and reason are always compared; absent means NA. Returns the
# result table, or NULL for a case that raises.
.assert_case <- function(case, on_error = "raise") {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  exp <- case$expect
  info <- sprintf(
    "%s %s: %s",
    case$source_db,
    case$how,
    encodeString(case$input, quote = "'")
  )
  run <- function() {
    check_id(
      case$input,
      source_db = case$source_db,
      how = case$how,
      species = case$species,
      version = case$version,
      on_error = on_error
    )
  }
  if (!is.null(exp$raises)) {
    expect_error(run(), class = .corpus_errors[[exp$raises]], info = info)
    return(invisible(NULL))
  }
  warned <- character(0)
  res <- withCallingHandlers(
    run(),
    biobouncer_warning_species_ignored = function(w) {
      warned <<- c(warned, "species_ignored")
      invokeRestart("muffleWarning")
    }
  )
  expect_identical(
    warned,
    if (is.null(exp$warning)) character(0) else exp$warning,
    info = info
  )
  expect_identical(res$valid, .or_na(exp$valid, NA), info = info)
  expect_identical(res$normalized, .or_na(exp$normalized), info = info)
  expect_identical(res$suggestion, .or_na(exp$suggestion), info = info)
  expect_identical(
    res$suggestion_kind,
    .or_na(exp$suggestion_kind),
    info = info
  )
  expect_identical(res$reason, .or_na(exp$reason), info = info)
  for (key in intersect(c("how", "species", "version"), names(exp))) {
    expect_identical(res[[key]], .or_na(exp[[key]]), info = info)
  }
  invisible(res)
}
