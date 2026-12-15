.assert_check_args <- function(x, source_db, how, species, version, refresh) {
  checkmate::assert_atomic(x, .var.name = "x")
  if (is.logical(x) && !all(is.na(x))) {
    cli::cli_abort(
      "{.arg x} is logical. Pass identifiers as character.",
      class = "biobouncer_error_invalid_argument"
    )
  }
  checkmate::assert_string(source_db, .var.name = "source_db")
  checkmate::assert_string(how, .var.name = "how")
  checkmate::assert_flag(refresh, .var.name = "refresh")
  if (!is.null(species)) {
    checkmate::assert_scalar(species, na.ok = FALSE, .var.name = "species")
  }
  if (!is.null(version)) {
    checkmate::assert_scalar(version, na.ok = FALSE, .var.name = "version")
  }
}

.assert_mode_supported <- function(how) {
  known <- c("pattern", "cache", "remote", "existence")
  if (!how %in% known) {
    cli::cli_abort(
      c(
        "Invalid {.arg how} value {.val {how}}.",
        i = "Choose one of {.val {known}}."
      ),
      class = "biobouncer_error_invalid_mode"
    )
  }
}

.assert_on_error <- function(on_error) {
  known <- c("raise", "indeterminate")
  if (
    !is.character(on_error) ||
      length(on_error) != 1L ||
      is.na(on_error)
  ) {
    cli::cli_abort(
      c(
        "{.arg on_error} has to be a single string.",
        i = "Choose one of {.val {known}}."
      ),
      class = "biobouncer_error_invalid_on_error"
    )
  }
  if (!on_error %in% known) {
    cli::cli_abort(
      c(
        "Invalid {.arg on_error} value {.val {on_error}}.",
        i = "Choose one of {.val {known}}."
      ),
      class = "biobouncer_error_invalid_on_error"
    )
  }
}

# Coerce the input to character. A plain double that holds a whole number is
# written in full, with no exponent or decimal, so 100000 is "100000" and not
# "1e+05". Missing values, NaN included, stay NA.
.as_input_character <- function(x) {
  is_na <- is.na(x)
  if (typeof(x) == "double" && !is.object(x)) {
    out <- as.character(x)
    whole <- !is_na & is.finite(x) & x == trunc(x)
    # Adding 0 turns a negative zero into 0, so it is written as "0".
    out[whole] <- sprintf("%.0f", x[whole] + 0)
  } else {
    out <- as.character(x)
  }
  out[is_na] <- NA_character_
  out
}

# Describe the species a source accepts, for the unknown-species error: each map
# entry as "name (common, taxon N)", in spec order.
.accepted_species <- function(block) {
  paste(
    vapply(
      block$map,
      function(e) sprintf("%s (%s, taxon %s)", e$name, e$common, e$taxon),
      character(1)
    ),
    collapse = ", "
  )
}

# The map entry whose taxon equals the number n, or NULL.
.species_by_taxon <- function(block, n) {
  for (entry in block$map) {
    if (isTRUE(as.numeric(entry$taxon) == n)) {
      return(entry)
    }
  }
  NULL
}

# The map entry whose name or common name equals s ignoring case, or NULL.
.species_by_name <- function(block, s) {
  folded <- tolower(s)
  for (entry in block$map) {
    names <- c(entry$name, entry$common)
    if (any(tolower(names) == folded)) {
      return(entry)
    }
  }
  NULL
}

# The canonical species name for the species argument, or NULL for none. A
# source with a species map accepts the map's name or common name in any case,
# or an NCBI taxon id as a whole number or a string of ASCII digits. Any other
# value raises an error of class biobouncer_error_unknown_species that lists
# what the source accepts. A source without a species map does not check
# species: a given species is dropped and one warning of class
# biobouncer_warning_species_ignored names the source. Runs before any check,
# so a bad species stops the call before any lookup or network request.
.resolve_species <- function(source, species) {
  if (is.null(species)) {
    return(NULL)
  }
  block <- source[["species"]]
  if (is.null(block)) {
    cli::cli_warn(
      "The {.arg species} argument is ignored for {.val {source$key}}, which does not check species.",
      class = "biobouncer_warning_species_ignored"
    )
    return(NULL)
  }
  entry <- NULL
  if (is.numeric(species) && is.finite(species) && species == trunc(species)) {
    entry <- .species_by_taxon(block, species)
  } else if (is.character(species)) {
    entry <- if (grepl("^[0-9]+$", species, perl = TRUE)) {
      .species_by_taxon(block, as.numeric(species))
    } else {
      .species_by_name(block, species)
    }
  }
  if (is.null(entry)) {
    accepted <- .accepted_species(block)
    cli::cli_abort(
      c(
        "Unknown species {.val {species}} for {.val {source$key}}.",
        i = "Use one of: {accepted}."
      ),
      class = c(
        "biobouncer_error_unknown_species",
        "biobouncer_error_invalid_argument"
      )
    )
  }
  entry$name
}

# The mode that answers and its snapshot version, as list(mode, version).
# Pattern and remote modes answer as asked. Cache mode uses the named version,
# else the pinned default_version when installed, else the newest installed
# snapshot that is not "sample"; with none of those it raises. Existence mode
# answers from the same snapshot when there is one, and raises like cache mode
# for a named version that is not installed. With no version and no snapshot it
# checks remotely when the source has a resolver, else by pattern.
.resolve_mode <- function(source_db, source, how, version) {
  if (how %in% c("pattern", "remote")) {
    return(list(mode = how, version = NULL))
  }
  if (!is.null(version)) {
    return(list(mode = "cache", version = as.character(version)))
  }
  version <- .default_cache_version(source_db, source)
  if (!is.null(version)) {
    return(list(mode = "cache", version = version))
  }
  if (identical(how, "cache")) {
    .abort_no_default_snapshot(source_db, source)
  }
  if (!is.null(source$remote)) {
    return(list(mode = "remote", version = NULL))
  }
  list(mode = "pattern", version = NULL)
}

#' Check biological identifiers
#'
#' Validate a vector of identifiers against a source. `pattern` mode checks that
#' each identifier is well-formed. `cache` mode also checks that it exists in a
#' pinned local snapshot (see [biobouncer_snapshots()]). `remote` mode checks live
#' existence against the source API. `existence` mode answers from a snapshot
#' when one is installed, otherwise checks remotely, and for a source with no
#' resolver checks the pattern.
#'
#' A value with leading or trailing whitespace (tabs, line breaks, non-breaking
#' spaces, and the other Unicode whitespace) is invalid, and the suggestion is
#' the trimmed value or the trimmed value's own repair. A value that is only
#' whitespace is invalid with no suggestion, like `""`. A value in another form
#' of the same id gets a `"format"` suggestion: a wrong case, an unpadded local
#' id, the underscore form (`MONDO_0005148`), or an IRI under a base the source
#' lists (`http://purl.obolibrary.org/obo/MONDO_0005148`). A versioned Ensembl id
#' (`ENSG00000139618.15`) and a UniProt isoform (`P04637-2`) are valid and keep
#' the form given; cache and remote modes look up the base id. An HGVS protein
#' change in one-letter codes (`NP_000537.3:p.R175H`) is valid, and `normalized`
#' gives it in three-letter codes.
#'
#' @param x A vector of identifiers. Coerced to character. A whole number is
#'   written in full (`100000` becomes `"100000"`, not `"1e+05"`), and `NaN`
#'   counts as missing.
#' @param source_db Source key, for example `"mondo"`. See [sources()].
#' @param how Checking mode: `"pattern"` (offline, shape only), `"cache"`
#'   (offline existence against a snapshot), `"remote"` (live existence against
#'   the source API), or `"existence"` (a snapshot when one is installed,
#'   otherwise remote, or pattern for a source with no resolver). The `how`
#'   column names the mode that answered: `"pattern"`, `"cache"`, or
#'   `"remote"`, never `"existence"`.
#' @param species Optional species for a species-aware source (`ensembl`,
#'   `uniprot`): a name such as `"mus_musculus"`, a common name such as
#'   `"mouse"` (either in any case), or an NCBI taxon id as a number or a string
#'   of digits (`10090` or `"10090"`). Any other value is an error of class
#'   `biobouncer_error_unknown_species` that lists the accepted species. An id
#'   of a different species is invalid: Ensembl is checked from its id prefix
#'   (in `pattern` and `remote` modes), and UniProt from the entry's organism in
#'   `remote` mode. The `species` column holds the canonical name. A source that
#'   does not check species ignores the argument: the `species` column is `NA`
#'   and the call gives one warning of class
#'   `biobouncer_warning_species_ignored`.
#' @param version Snapshot version for `cache` and `existence` modes. With no
#'   version, both use the source's pinned version, else the newest installed
#'   snapshot that is not the bundled `"sample"`; pass `version = "sample"` to
#'   use the sample. In `cache` mode with no such snapshot, the call raises an
#'   error of class `biobouncer_error_missing_snapshot`; `existence` mode checks
#'   remotely instead. A named version that is not installed raises that error
#'   in both modes. Ignored in `pattern` and `remote` modes.
#' @param refresh In remote checks, skip any cached response and refetch. Ignored
#'   by the offline modes.
#' @param on_error How a per-id remote failure is handled. `"raise"` (the
#'   default) lets the failure unwind the whole call. `"indeterminate"` leaves
#'   just that id `NA` with the failure message in its `error` column and checks
#'   the rest of the batch, so one unreachable id does not lose the others.
#'   Ignored by the offline modes.
#' @return A [tibble][tibble::tibble] with one row per element of `x` and the
#'   columns `input`, `valid`, `normalized`, `suggestion`, `suggestion_kind`,
#'   `reason`, `source_db`, `version`, `species`, `how`, and `error`.
#'   `suggestion_kind` says where a suggestion came from, and is `NA` exactly
#'   when `suggestion` is `NA`: `"format"` for the same id written differently
#'   (case, padding, prefix, whitespace, underscore or IRI form), `"replaced"`
#'   for the successor of a retired or merged id, `"alias"` for the approved
#'   symbol of an alias, and `"nearest"` for an edit-distance guess, which
#'   [repair_id()] applies only with `fuzzy = TRUE`.
#'
#'   `reason` says why an invalid value failed, and is `NA` for a valid,
#'   missing, or indeterminate one. When several codes apply, the first in this
#'   list wins:
#'   * `"wrong_prefix"`: a CURIE whose prefix belongs to another source, such
#'     as `"GO:0006915"` checked against `"mondo"`. Only a source with a CURIE
#'     prefix gives it.
#'   * `"malformed"`: not the source's shape, including surrounding whitespace,
#'     an empty value, and anything a `"format"` suggestion fixes, such as
#'     `"tp53"` in HGNC cache mode.
#'   * `"species_mismatch"`: a well-formed id of another species than
#'     `species`.
#'   * `"not_current"`: known to the source but not a current id: retired,
#'     obsolete, merged, secondary, withdrawn, an inactive UniProt entry, or an
#'     HGNC previous or alias symbol.
#'   * `"not_found"`: well formed, but absent from the snapshot or the source. A
#'     `"nearest"` suggestion keeps this reason.
#'
#'   Pattern mode gives only the first three. Existence mode gives the reason
#'   of the mode that answered.
#' @seealso [is_valid_id()], [sources()], [source_info()], [biobouncer_snapshots()].
#' @examples
#' check_id(c("MONDO:0005148", "mondo:5148", "MONDO_0005148"), source_db = "mondo")
#' check_id("MONDO:0005148", source_db = "mondo", how = "cache", version = "sample")
#' check_id(c("MLL", "ERBB1", "TP52"), "hgnc", how = "cache", version = "sample")
#' @export
check_id <- function(
  x,
  source_db,
  how = "pattern",
  species = NULL,
  version = NULL,
  refresh = FALSE,
  on_error = "raise"
) {
  .assert_check_args(x, source_db, how, species, version, refresh)
  .assert_mode_supported(how)
  .assert_on_error(on_error)
  source <- .get_source(source_db)
  species <- .resolve_species(source, species)

  x <- .as_input_character(x)
  n <- length(x)
  is_na <- is.na(x)

  plan <- .resolve_mode(source_db, source, how, version)
  error_col <- rep(NA_character_, n)
  if (identical(plan$mode, "cache")) {
    verdicts <- .cache_verdicts(
      source,
      x,
      is_na,
      .snapshot_set(source_db, plan$version),
      .snapshot_retired(source_db, plan$version)
    )
    version_col <- rep(plan$version, n)
  } else if (identical(plan$mode, "remote")) {
    verdicts <- .remote_verdicts(source, x, is_na, species, refresh, on_error)
    call_stamp <- .utc_stamp()
    version_col <- ifelse(is.na(verdicts$version), call_stamp, verdicts$version)
    error_col <- verdicts$error
  } else {
    verdicts <- .pattern_verdicts(source, x, is_na, species)
    version_col <- rep(NA_character_, n)
  }

  species_val <- if (is.null(species)) NA_character_ else species
  tibble::tibble(
    input = x,
    valid = verdicts$valid,
    normalized = verdicts$normalized,
    suggestion = verdicts$suggestion,
    suggestion_kind = verdicts$kind,
    reason = verdicts$reason,
    source_db = rep(source_db, n),
    version = version_col,
    species = rep(species_val, n),
    how = rep(plan$mode, n),
    error = error_col
  )
}

#' Test biological identifiers
#'
#' A convenience wrapper over [check_id()] that returns only its `valid`
#' column: `TRUE`, `FALSE`, or `NA` for each input.
#'
#' @inheritParams check_id
#' @return A logical vector, one element per element of `x`. `NA` is a missing
#'   input, or, under `on_error = "indeterminate"`, an id whose remote check
#'   could not complete.
#' @seealso [check_id()].
#' @examples
#' is_valid_id(c("MONDO:0005148", "mondo:5148"), source_db = "mondo")
#' @export
is_valid_id <- function(
  x,
  source_db,
  how = "pattern",
  species = NULL,
  version = NULL,
  refresh = FALSE,
  on_error = "raise"
) {
  check_id(
    x,
    source_db = source_db,
    how = how,
    species = species,
    version = version,
    refresh = refresh,
    on_error = on_error
  )$valid
}
