# Validate and repair a whole column in one call. report_id() classes the
# check_id() table so it prints with a summary; repair_id() returns a repaired
# vector for dplyr::mutate(). Both are thin wrappers over check_id(), so the R,
# Python, and JS packages stay in lockstep through the conformance corpus.

#' Validate and report on a column of identifiers
#'
#' `report_id()` runs [check_id()] over a column and returns its result table
#' with the extra class `biobouncer_report`, so it prints with a one-line summary of
#' how many values are valid, repairable, invalid, or missing. A value is
#' repairable when [repair_id()] fixes it by default: an invalid value whose
#' suggestion is not an edit-distance guess (`suggestion_kind` other than
#' `"nearest"`). The summary names the mode that answered, so a report run in
#' `existence` mode says `cache`, `remote`, or `pattern`. Use [repair_id()]
#' inside `dplyr::mutate()` to substitute the fixable values. For enforcing
#' validity inside a framework, reach for the adapters such as [id_predicate()].
#'
#' @inheritParams check_id
#' @param x A column of identifiers for `report_id()`, or a `biobouncer_report`
#'   for the `print()` method.
#' @return A [tibble][tibble::tibble], as returned by [check_id()], with the extra
#'   class `biobouncer_report`. Calling `summary()` on it returns a one-row tibble of
#'   counts.
#' @seealso [repair_id()], [check_id()].
#' @examples
#' report_id(c("MONDO:0005148", "mondo:5148"), "mondo")
#' @export
report_id <- function(
  x,
  source_db,
  how = "pattern",
  species = NULL,
  version = NULL,
  refresh = FALSE,
  on_error = "raise"
) {
  res <- check_id(
    x,
    source_db = source_db,
    how = how,
    species = species,
    version = version,
    refresh = refresh,
    on_error = on_error
  )
  class(res) <- c("biobouncer_report", class(res))
  res
}

#' Repair a column of identifiers
#'
#' Returns `x` with every fixable value substituted by its suggestion. An invalid
#' value is replaced when its `suggestion_kind` is `"format"` (the same id
#' written differently), `"replaced"` (the successor of a retired id), or
#' `"alias"` (the approved symbol of an alias). A `"nearest"` suggestion is an
#' edit-distance guess, so it is applied only with `fuzzy = TRUE`. Valid values,
#' invalid values with no suggestion, and missing values are returned unchanged,
#' so the result is the same length and order as `x`. It works inside
#' `dplyr::mutate()`.
#'
#' @inheritParams check_id
#' @param fuzzy Also apply `"nearest"` suggestions. Off by default, so a guess
#'   such as `BRCA3` to `BRCA1` never changes data unless asked for.
#' @return A character vector the same length as `x`.
#' @seealso [report_id()], [check_id()].
#' @examples
#' repair_id(c("MONDO:0005148", "mondo:5148"), "mondo")
#' repair_id(c("MLL", "TP52"), "hgnc", how = "cache", version = "sample")
#' repair_id(
#'   c("MLL", "TP52"),
#'   "hgnc",
#'   how = "cache",
#'   version = "sample",
#'   fuzzy = TRUE
#' )
#' @export
repair_id <- function(
  x,
  source_db,
  how = "pattern",
  species = NULL,
  version = NULL,
  refresh = FALSE,
  on_error = "raise",
  fuzzy = FALSE
) {
  res <- check_id(
    x,
    source_db = source_db,
    how = how,
    species = species,
    version = version,
    refresh = refresh,
    on_error = on_error
  )
  checkmate::assert_flag(fuzzy, .var.name = "fuzzy")
  repaired <- res$input
  fixable <- .is_repairable(res, fuzzy)
  repaired[fixable] <- res$suggestion[fixable]
  repaired
}

# Disjoint display buckets that sum to the total: valid, repairable (an invalid
# value whose suggestion repair_id() applies by default), invalid (the rest of
# the invalid values), missing, and indeterminate.
.report_counts <- function(x) {
  counts <- .summarize_results(x)
  list(
    total = counts$total,
    valid = counts$valid,
    repairable = counts$repairable,
    invalid = counts$invalid - counts$repairable,
    missing = counts$missing,
    indeterminate = counts$indeterminate
  )
}

#' @param object A `biobouncer_report`, as returned by [report_id()].
#' @param ... Ignored.
#' @rdname report_id
#' @export
summary.biobouncer_report <- function(object, ...) {
  # Shared schema semantics, matching the Python Report.summary: invalid counts
  # every failed value, and repairable is the subset of those that repair_id()
  # fixes by default.
  counts <- .summarize_results(object)
  tibble::tibble(
    total = counts$total,
    valid = counts$valid,
    invalid = counts$invalid,
    repairable = counts$repairable,
    missing = counts$missing,
    indeterminate = counts$indeterminate
  )
}

#' @rdname report_id
#' @export
print.biobouncer_report <- function(x, ...) {
  counts <- .report_counts(x)
  src <- if (nrow(x)) x$source_db[[1L]] else NA_character_
  how_mode <- if (nrow(x)) x$how[[1L]] else NA_character_
  parts <- sprintf(
    "%d valid, %d repairable, %d invalid, %d missing",
    counts$valid,
    counts$repairable,
    counts$invalid,
    counts$missing
  )
  if (counts$indeterminate > 0) {
    parts <- paste0(parts, sprintf(", %d indeterminate", counts$indeterminate))
  }
  cat(sprintf(
    "# biobouncer report on %s (%s mode): %s of %d\n",
    src,
    how_mode,
    parts,
    counts$total
  ))
  NextMethod()
  invisible(x)
}
