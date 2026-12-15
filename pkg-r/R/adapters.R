# Adapters wrap the core classifier for other validation frameworks. They never
# duplicate validation logic; each one calls check_id() and reads its verdicts.

# Whether an adapter lets each row through: valid, or missing. A missing value
# is left to the caller. An invalid value fails, and so does an id whose remote
# check could not complete, so an unchecked value is never passed silently.
# Mirrors passes() in the Python package.
.passes <- function(res) {
  res$valid %in% TRUE | (is.na(res$valid) & is.na(res$error))
}

# The adapter message for each row that does not pass, NA for one that does. An
# invalid id reads "'MLL' is not a valid hgnc id; did you mean KMT2A?", without
# the second clause when there is no suggestion. An id whose remote check could
# not complete reads "'X' could not be checked against mondo: <reason>". The
# input is shown as given, in single quotes. Mirrors failure_message() in the
# Python package.
.failure_messages <- function(res) {
  out <- rep(NA_character_, nrow(res))
  bad <- res$valid %in% FALSE
  out[bad] <- sprintf(
    "'%s' is not a valid %s id",
    res$input[bad],
    res$source_db[bad]
  )
  hint <- bad & !is.na(res$suggestion)
  out[hint] <- sprintf("%s; did you mean %s?", out[hint], res$suggestion[hint])
  unchecked <- is.na(res$valid) & !is.na(res$error)
  out[unchecked] <- sprintf(
    "'%s' could not be checked against %s: %s",
    res$input[unchecked],
    res$source_db[unchecked],
    res$error[unchecked]
  )
  out
}

# One message for the failures of a call. A single failure is its own message.
# Several are joined in first-seen order, each made a sentence (a period added
# unless it already ends with one or a question mark), separated by one space.
# At most `shown` distinct messages are listed; a last sentence counts the
# failing values left out.
.failure_text <- function(messages, shown = 3L) {
  distinct <- unique(messages)
  listed <- distinct[seq_len(min(length(distinct), shown))]
  left_out <- sum(!(messages %in% listed))
  if (length(listed) == 1L && left_out == 0L) {
    return(listed)
  }
  ends <- grepl("[.?]$", listed)
  sentences <- ifelse(ends, listed, paste0(listed, "."))
  text <- paste(sentences, collapse = " ")
  if (left_out > 0L) {
    more <- if (left_out == 1L) {
      "1 more id failed."
    } else {
      sprintf("%d more ids failed.", left_out)
    }
    text <- paste(text, more)
  }
  text
}

#' Check that identifiers are valid
#'
#' A checkmate-style check function. Returns `TRUE` when every element of `x` is
#' a valid identifier for `source_db`, otherwise a message describing the
#' failure. A missing element (`NA`) is not a failure. An id whose remote check
#' could not complete (under `on_error = "indeterminate"`) is a failure, so an
#' unchecked value never passes. Pairs with [assert_valid_id()] and
#' [test_valid_id()].
#'
#' The message names each failing value and its suggestion, for example
#' `'MLL' is not a valid hgnc id; did you mean KMT2A?`. With several failures,
#' the first three distinct messages are listed and the rest are counted.
#'
#' @inheritParams check_id
#' @return `TRUE` if all elements pass, otherwise a message string.
#' @seealso [assert_valid_id()], [test_valid_id()], [is_valid_id()].
#' @examples
#' check_valid_id(c("MONDO:0005148", "MONDO:0018076"), "mondo")
#' check_valid_id("mondo:5148", "mondo")
#' check_valid_id(c("MLL", "TP53", "NOTAGENE"), "hgnc", how = "cache", version = "sample")
#' @export
check_valid_id <- function(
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
  ok <- .passes(res)
  if (all(ok)) {
    return(TRUE)
  }
  # checkmate adds the final period when it reports the message.
  sub("[.]$", "", .failure_text(.failure_messages(res)[!ok]))
}

#' Assert that identifiers are valid
#'
#' A checkmate-style assertion. Throws an error when any element of `x` does not
#' pass [check_valid_id()], otherwise returns `x` invisibly. The error names the
#' failing values and their suggestions.
#'
#' @inheritParams check_id
#' @param .var.name Name for `x` to use in error messages.
#' @param add A checkmate `AssertCollection` to push messages onto, or `NULL`.
#' @return `x` invisibly on success.
#' @seealso [check_valid_id()], [test_valid_id()].
#' @examples
#' assert_valid_id(c("MONDO:0005148", "MONDO:0018076"), "mondo")
#' try(assert_valid_id("mondo:5148", "mondo"))
#' @export
assert_valid_id <- function(
  x,
  source_db,
  how = "pattern",
  species = NULL,
  version = NULL,
  refresh = FALSE,
  on_error = "raise",
  .var.name = checkmate::vname(x),
  add = NULL
) {
  res <- check_valid_id(
    x,
    source_db = source_db,
    how = how,
    species = species,
    version = version,
    refresh = refresh,
    on_error = on_error
  )
  if (!isTRUE(res)) {
    # checkmate ends the message with a period, so a closing question moves into
    # brackets: "... mondo id (did you mean MONDO:0005148?)." and not "?.".
    res <- sub("; did you mean (.*)[?]$", " (did you mean \\1?)", res)
  }
  checkmate::makeAssertion(x, res, .var.name, add)
}

#' Test whether identifiers are valid
#'
#' A checkmate-style test. Returns a single `TRUE` when every element of `x`
#' passes [check_valid_id()], otherwise `FALSE`.
#'
#' @inheritParams check_id
#' @return A single logical.
#' @seealso [check_valid_id()], [assert_valid_id()].
#' @examples
#' test_valid_id(c("MONDO:0005148", "MONDO:0018076"), "mondo")
#' test_valid_id("mondo:5148", "mondo")
#' @export
test_valid_id <- function(
  x,
  source_db,
  how = "pattern",
  species = NULL,
  version = NULL,
  refresh = FALSE,
  on_error = "raise"
) {
  isTRUE(check_valid_id(
    x,
    source_db = source_db,
    how = how,
    species = species,
    version = version,
    refresh = refresh,
    on_error = on_error
  ))
}

#' Create a shinyvalidate rule
#'
#' Returns a rule function for use with `shinyvalidate::InputValidator`'s
#' `add_rule()`. The rule returns `NULL` when the input passes and a message
#' otherwise, such as `'MLL' is not a valid hgnc id; did you mean KMT2A?`.
#'
#' An empty input (`NULL`, `character(0)`, `NA`, or `""`) passes, so
#' `shinyvalidate::sv_required()` decides whether a value is needed. A longer
#' vector, such as the value of a multiple select, is checked element by
#' element, skipping `NA` and `""` elements. A value of only spaces is not
#' empty: it fails like any other invalid id. An input whose remote check could
#' not complete (under `on_error = "indeterminate"`) fails too. The message names
#' the first value that fails. This adapter does not depend on shinyvalidate; it
#' only produces a rule the package can consume.
#'
#' @inheritParams check_id
#' @param message Optional fixed message for an input that fails, used in place
#'   of the generated one.
#' @return A function of one argument suitable for `add_rule()`.
#' @seealso [check_valid_id()].
#' @examples
#' rule <- sv_biobouncer("mondo")
#' rule("MONDO:0005148")
#' rule("mondo:5148")
#' rule("")
#' @export
sv_biobouncer <- function(
  source_db,
  how = "pattern",
  species = NULL,
  version = NULL,
  refresh = FALSE,
  on_error = "raise",
  message = NULL
) {
  force(source_db)
  force(how)
  force(species)
  force(version)
  force(refresh)
  force(on_error)
  force(message)
  function(value) {
    if (!length(value)) {
      return(NULL)
    }
    # An empty element is left to sv_required(); it is not a failed id.
    text <- .as_input_character(value)
    given <- !is.na(text) & nzchar(text)
    if (!any(given)) {
      return(NULL)
    }
    res <- check_id(
      text[given],
      source_db = source_db,
      how = how,
      species = species,
      version = version,
      refresh = refresh,
      on_error = on_error
    )
    ok <- .passes(res)
    if (all(ok)) {
      return(NULL)
    }
    if (!is.null(message)) {
      return(message)
    }
    .failure_messages(res)[!ok][[1L]]
  }
}

#' Build a vectorized predicate for data-frame validation
#'
#' Returns a function of one argument that reports, element by element, whether
#' each value is a valid identifier for `source_db`. The predicate is the shape
#' that data-frame validation packages expect, so it drops straight into
#' `assertr::assert()`, a `validate::validator()` rule, or a pointblank
#' `col_vals_expr()` step, or into base `Filter()` and `vapply()`. It is the R
#' counterpart of the pandera check in the Python package.
#'
#' @inheritParams check_id
#' @return A function of one argument that returns a logical vector the same
#'   length as its input. A missing cell (`NA`) passes, so it is never dropped by
#'   a filter or flagged by a data-frame rule. A malformed or non-existent id is
#'   `FALSE`, and so is an id whose remote check could not complete (under
#'   `on_error = "indeterminate"`).
#' @seealso [is_valid_id()], [check_valid_id()].
#' @examples
#' is_mondo <- id_predicate("mondo")
#' ids <- c("MONDO:0005148", "mondo:5148", "MONDO:0018076")
#' is_mondo(ids)
#' ids[is_mondo(ids)]
#'
#' # The predicate takes the shape a data-frame validator expects, so it also
#' # applies to a column directly.
#' df <- data.frame(term = ids)
#' df[is_mondo(df$term), , drop = FALSE]
#' @export
id_predicate <- function(
  source_db,
  how = "pattern",
  species = NULL,
  version = NULL,
  refresh = FALSE,
  on_error = "raise"
) {
  force(source_db)
  force(how)
  force(species)
  force(version)
  force(refresh)
  force(on_error)
  function(x) {
    # A missing cell (NA) passes, so it is never dropped by a filter, matching
    # the pandera and narwhals checks in Python. An invalid or unchecked id is
    # FALSE.
    .passes(check_id(
      x,
      source_db = source_db,
      how = how,
      species = species,
      version = version,
      refresh = refresh,
      on_error = on_error
    ))
  }
}
