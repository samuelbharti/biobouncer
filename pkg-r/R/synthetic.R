# Generate a synthetic, labeled column of identifiers for any source. This mirrors
# the Python biobouncer.synthesize and the JS synthesize() element for element, so
# all three packages produce identical columns; the committed fixtures under
# inst/extdata/fixtures/columns are the shared parity gate. Each value is labeled
# with the verdict check_id() gives it in the requested mode, pattern or cache.

.synth_categories <- c("valid", "repairable", "invalid", "missing")

# Characters guaranteed to be outside every source pattern, used to turn a valid
# id into a hard invalid.
.synth_breakers <- c("!", " x", "##")

.increment_last_digit_run <- function(s, delta) {
  m <- gregexpr("[0-9]+", s, perl = TRUE)[[1]]
  if (length(m) == 1L && m[1] == -1L) {
    return(NA_character_)
  }
  starts <- as.integer(m)
  lens <- attr(m, "match.length")
  i <- length(starts)
  start <- starts[i]
  len <- lens[i]
  run <- substr(s, start, start + len - 1L)
  value <- as.numeric(run) + delta
  if (value < 0) {
    return(NA_character_)
  }
  rep <- sprintf("%.0f", value)
  if (nchar(rep) < len) {
    rep <- paste0(strrep("0", len - nchar(rep)), rep)
  }
  paste0(substr(s, 1L, start - 1L), rep, substr(s, start + len, nchar(s)))
}

.synth_valid_values <- function(spec, n, seed) {
  values <- spec$example
  if (n >= 2) {
    for (i in seq_len(n - 1L)) {
      candidate <- .increment_last_digit_run(spec$example, i + seed)
      if (!is.na(candidate) && !(candidate %in% values)) {
        values <- c(values, candidate)
      }
    }
  }
  values
}

.synth_repairable_values <- function(spec) {
  example <- spec$example
  candidates <- character(0)
  if (!is.null(spec$curie)) {
    idx <- regexpr(":", example, fixed = TRUE)
    if (idx > 0L) {
      head <- substr(example, 1L, idx - 1L)
      local <- substr(example, idx + 1L, nchar(example))
      if (tolower(head) != head) {
        candidates <- c(candidates, paste0(tolower(head), ":", local))
      }
      if (!is.null(spec$curie$pad_to) && grepl("^[0-9]+$", local)) {
        stripped <- sub("^0+", "", local)
        if (!nzchar(stripped)) {
          stripped <- "0"
        }
        if (stripped != local) {
          candidates <- c(candidates, paste0(head, ":", stripped))
        }
      }
    }
    return(candidates)
  }
  case <- if (!is.null(spec$normalize)) spec$normalize$case else NULL
  if (!is.null(case) && case == "upper" && tolower(example) != example) {
    candidates <- c(candidates, tolower(example))
  } else if (!is.null(case) && case == "lower" && toupper(example) != example) {
    candidates <- c(candidates, toupper(example))
  }
  candidates
}

.synth_invalid_values <- function(spec, n) {
  paste0(
    spec$example,
    .synth_breakers[seq_len(min(n, length(.synth_breakers)))]
  )
}

# A well-formed id not in any small snapshot: the example, digits bumped up.
.synth_wellformed_absent <- function(spec) {
  .increment_last_digit_run(spec$example, 9000000)
}

# The category of one check_id row. Repairable matches repair_id(): an
# edit-distance guess (kind "nearest") is not applied by default, so its input
# counts as invalid.
.synth_category <- function(res) {
  if (isTRUE(res$valid)) {
    return("valid")
  }
  if (is.na(res$valid)) {
    return("missing")
  }
  if (.is_repairable(res)) {
    return("repairable")
  }
  "invalid"
}

.synth_row <- function(source_db, value, how, version) {
  res <- check_id(value, source_db = source_db, how = how, version = version)
  list(
    input = res$input[1],
    category = .synth_category(res[1, ]),
    valid = res$valid[1],
    normalized = res$normalized[1],
    suggestion = res$suggestion[1],
    suggestion_kind = res$suggestion_kind[1],
    reason = res$reason[1]
  )
}

# Label values and keep up to `limit` that land in `target`. The count is checked
# before each value, so a limit of zero gives no rows. A repeated value is
# labeled once, but missing values are not deduplicated, so `missing = k` gives
# k missing rows.
.synth_rows_for <- function(source_db, values, target, limit, how, version) {
  rows <- list()
  seen <- character(0)
  for (value in values) {
    if (length(rows) >= limit) {
      break
    }
    if (!is.na(value)) {
      if (value %in% seen) {
        next
      }
      seen <- c(seen, value)
    }
    row <- .synth_row(source_db, value, how, version)
    if (identical(row$category, target)) {
      rows[[length(rows) + 1L]] <- row
    }
  }
  rows
}

# Raise unless n is a single non-negative whole number.
.synth_assert_count <- function(n, arg) {
  ok <- is.numeric(n) &&
    length(n) == 1L &&
    !is.na(n) &&
    is.finite(n) &&
    n >= 0 &&
    n == trunc(n)
  if (!ok) {
    cli::cli_abort(
      "{.arg {arg}} has to be a single non-negative whole number.",
      class = "biobouncer_error_invalid_argument"
    )
  }
}

# Raise unless how is "pattern" or "cache". Generation stays offline, so the
# remote and existence modes are refused.
.synth_assert_how <- function(how) {
  known <- c("pattern", "cache")
  if (
    !is.character(how) ||
      length(how) != 1L ||
      is.na(how) ||
      !how %in% known
  ) {
    cli::cli_abort(
      c(
        "Invalid {.arg how} for {.fn synthesize_ids}.",
        i = "Choose one of {.val {known}}."
      ),
      class = "biobouncer_error_invalid_mode"
    )
  }
}

.synth_interleave <- function(buckets) {
  ordered <- buckets[.synth_categories]
  depth <- max(vapply(ordered, length, integer(1)), 0L)
  out <- list()
  for (i in seq_len(depth)) {
    for (bucket in ordered) {
      if (i <= length(bucket)) {
        out[[length(out) + 1L]] <- bucket[[i]]
      }
    }
  }
  out
}

#' Generate a synthetic column of identifiers
#'
#' `synthesize_ids()` builds a small "messy column" for a source: a mix of
#' well-formed ids, repairable ids (a wrong-case or unpadded form that suggests a
#' valid one), hard-invalid ids, and missing cells. Each value is labeled with the
#' verdict [check_id()] gives it, and the column matches what the Python and
#' JavaScript `synthesize()` produce for the same source. It works in `pattern`
#' mode (the shape) for any source and in `cache` mode (the snapshot) for a source
#' that ships one. It is useful for exercising a validation pipeline (feed the
#' column to [report_id()], [repair_id()], or an adapter) without hand-writing
#' test data. The generation is deterministic and offline.
#'
#' @param source_db Source key, for example `"mondo"`. See [sources()].
#' @param how Checking mode to label against: `"pattern"` (the shape, any source)
#'   or `"cache"` (the snapshot; only for a source that ships one).
#' @param version In cache mode, the snapshot version. Defaults to `"sample"`.
#' @param n_valid How many well-formed or in-snapshot ids to include. A source with
#'   no numeric part yields just the example.
#' @param n_repairable How many repairable ids (a wrong-case or unpadded form that
#'   suggests a valid id, or in cache mode a retired id that maps to a successor).
#'   `ec`, `hgvs`, and `hgnc` have no pattern-mode repairable form, so they yield
#'   none there.
#' @param n_invalid How many hard-invalid ids (neither valid nor suggestible).
#' @param missing How many missing cells (`NA`). Each count is a single
#'   non-negative whole number, and a category never exceeds its count, so all
#'   counts at zero give an empty column.
#' @param seed Shifts the numeric variants, for a different but still deterministic
#'   column (pattern mode).
#' @return A [tibble][tibble::tibble] with the columns `input`, `category`
#'   (`"valid"`, `"repairable"`, `"invalid"`, or `"missing"`), and the `valid`,
#'   `normalized`, `suggestion`, `suggestion_kind`, and `reason` the checker
#'   returned for that input. A `"repairable"` row is one [repair_id()] fixes
#'   by default, so an input whose only suggestion is an edit-distance guess is
#'   `"invalid"`. Categories a source cannot produce are absent.
#' @seealso [report_id()], [check_id()].
#' @examples
#' synthesize_ids("mondo")
#' @export
synthesize_ids <- function(
  source_db,
  how = "pattern",
  version = NULL,
  n_valid = 2,
  n_repairable = 1,
  n_invalid = 1,
  missing = 1,
  seed = 0
) {
  spec <- .get_source(source_db)
  .synth_assert_how(how)
  .synth_assert_count(n_valid, "n_valid")
  .synth_assert_count(n_repairable, "n_repairable")
  .synth_assert_count(n_invalid, "n_invalid")
  .synth_assert_count(missing, "missing")
  if (identical(how, "cache")) {
    if (is.null(version)) {
      version <- "sample"
    }
    ids <- sort(.snapshot_set(source_db, version), method = "radix")
    retired <- .snapshot_retired(source_db, version)
    valid_values <- ids[seq_len(min(n_valid, length(ids)))]
    repairable_values <- c(
      sort(names(retired), method = "radix"),
      .synth_repairable_values(spec)
    )
    absent <- .synth_wellformed_absent(spec)
    invalid_values <- if (is.na(absent)) character(0) else absent
  } else {
    valid_values <- .synth_valid_values(spec, n_valid, seed)
    repairable_values <- .synth_repairable_values(spec)
    invalid_values <- .synth_invalid_values(spec, length(.synth_breakers))
  }
  buckets <- list(
    valid = .synth_rows_for(
      source_db,
      valid_values,
      "valid",
      n_valid,
      how,
      version
    ),
    repairable = .synth_rows_for(
      source_db,
      repairable_values,
      "repairable",
      n_repairable,
      how,
      version
    ),
    invalid = .synth_rows_for(
      source_db,
      invalid_values,
      "invalid",
      n_invalid,
      how,
      version
    ),
    missing = .synth_rows_for(
      source_db,
      rep(NA_character_, missing),
      "missing",
      missing,
      how,
      version
    )
  )
  rows <- .synth_interleave(buckets)
  chr <- function(field) {
    vapply(
      rows,
      function(r) {
        v <- r[[field]]
        if (is.null(v) || is.na(v)) NA_character_ else as.character(v)
      },
      character(1)
    )
  }
  tibble::tibble(
    input = chr("input"),
    category = vapply(rows, function(r) r$category, character(1)),
    valid = vapply(
      rows,
      function(r) if (is.null(r$valid)) NA else r$valid,
      logical(1)
    ),
    normalized = chr("normalized"),
    suggestion = chr("suggestion"),
    suggestion_kind = chr("suggestion_kind"),
    reason = chr("reason")
  )
}
