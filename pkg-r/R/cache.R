# Cache mode: offline existence checks against a pinned snapshot of valid ids.

.read_ids <- function(path) {
  ids <- trimws(readLines(path, warn = FALSE, encoding = "UTF-8"))
  ids[nzchar(ids)]
}

# Write lines to a path atomically: write a temporary file in the same directory,
# then rename it over the target in one step. A crash or a concurrent reader never
# sees a half-written file, so a truncated snapshot or cache cannot silently
# report valid ids as invalid. When the rename fails (on Windows a rename can fail
# over an existing file), fall back to an overwriting copy. When that fails too,
# raise, so a failed write is never silent. rename and copy are parameters only
# so a test can simulate a failure.
.atomic_write_lines <- function(
  lines,
  path,
  rename = file.rename,
  copy = file.copy
) {
  tmp <- paste0(path, ".", Sys.getpid(), ".tmp")
  writeLines(lines, tmp)
  if (isTRUE(suppressWarnings(rename(tmp, path)))) {
    return(invisible(path))
  }
  copied <- isTRUE(suppressWarnings(copy(tmp, path, overwrite = TRUE)))
  unlink(tmp)
  if (!copied) {
    cli::cli_abort(
      c(
        "Could not write {.file {path}}.",
        i = "Both the rename and the copy of the temporary file failed."
      ),
      class = "biobouncer_error_write"
    )
  }
  invisible(path)
}

.bundled_snapshots_dir <- function() {
  system.file("extdata", "snapshots", package = "biobouncer")
}

# Locate a snapshot file, plain or gzipped, user cache before bundled. suffix is
# ".txt" for the id set or ".retired.tsv" for the retired map. readLines() reads a
# .gz path transparently, so only the lookup needs to know about compression.
.find_snapshot <- function(source_db, version, suffix) {
  .validate_version(version)
  roots <- c(biobouncer_cache_dir(), .bundled_snapshots_dir())
  for (root in roots) {
    if (!nzchar(root)) {
      next
    }
    for (ext in c(suffix, paste0(suffix, ".gz"))) {
      path <- file.path(root, source_db, paste0(version, ext))
      if (file.exists(path)) {
        return(path)
      }
    }
  }
  NA_character_
}

.snapshot_file <- function(source_db, version) {
  .find_snapshot(source_db, version, ".txt")
}

.retired_file <- function(source_db, version) {
  .find_snapshot(source_db, version, ".retired.tsv")
}

.snapshot_versions <- function(source_db) {
  dirs <- c(
    file.path(biobouncer_cache_dir(), source_db),
    if (nzchar(.bundled_snapshots_dir())) {
      file.path(.bundled_snapshots_dir(), source_db)
    }
  )
  versions <- character(0)
  for (d in dirs) {
    if (dir.exists(d)) {
      versions <- c(
        versions,
        sub("\\.txt(\\.gz)?$", "", list.files(d, pattern = "\\.txt(\\.gz)?$"))
      )
    }
  }
  # Radix sort gives code-point order, as Python's sorted() does, so R and Python
  # list installed versions in the same order.
  sort(unique(versions), method = "radix")
}

# Split a version into alternating text and digit runs, always starting and
# ending with a text run that may be empty: "3.10.0" gives "", "3", ".", "10",
# ".", "0", "". The same split as Python's re.split(r"(\d+)", version), so the
# odd positions are always text and the even positions always digits.
.version_runs <- function(v) {
  m <- gregexpr("[0-9]+", v)[[1]]
  if (m[1] == -1L) {
    return(v)
  }
  starts <- as.integer(m)
  ends <- starts + attr(m, "match.length") - 1L
  text <- substring(v, c(1L, ends + 1L), c(starts - 1L, nchar(v)))
  digits <- substring(v, starts, ends)
  runs <- character(2L * length(digits) + 1L)
  runs[c(TRUE, FALSE)] <- text
  runs[c(FALSE, TRUE)] <- digits
  runs
}

# Compare two strings by code point: -1, 0, or 1.
.cp_compare <- function(a, b) {
  if (identical(a, b)) {
    return(0L)
  }
  if (identical(sort(c(a, b), method = "radix")[1], a)) -1L else 1L
}

# Compare two digit runs as whole numbers, of any length: -1, 0, or 1.
.digits_compare <- function(a, b) {
  a <- sub("^0+(?=.)", "", a, perl = TRUE)
  b <- sub("^0+(?=.)", "", b, perl = TRUE)
  if (nchar(a) != nchar(b)) {
    return(if (nchar(a) < nchar(b)) -1L else 1L)
  }
  .cp_compare(a, b)
}

# Natural order of two version strings: -1, 0, or 1. Digit runs compare as
# numbers, so "3.10.0" is newer than "3.9.0"; text runs compare by code point. A
# version that runs out first is older when the runs so far are equal, and a
# full tie (such as "07" and "7") falls back to plain code-point order.
.version_compare <- function(a, b) {
  ra <- .version_runs(a)
  rb <- .version_runs(b)
  for (i in seq_len(min(length(ra), length(rb)))) {
    cmp <- if (i %% 2L == 0L) {
      .digits_compare(ra[i], rb[i])
    } else {
      .cp_compare(ra[i], rb[i])
    }
    if (cmp != 0L) {
      return(cmp)
    }
  }
  if (length(ra) != length(rb)) {
    return(if (length(ra) < length(rb)) -1L else 1L)
  }
  .cp_compare(a, b)
}

# The newest of several versions in natural order.
.newest_version <- function(versions) {
  best <- versions[1]
  for (v in versions[-1]) {
    if (.version_compare(v, best) > 0L) {
      best <- v
    }
  }
  best
}

# The snapshot version cache and existence modes use when the caller gives none.
# Prefers the source's pinned default_version when a snapshot for it is
# installed, then the newest installed version that is not "sample". The
# bundled sample is never picked here; a caller names it with version =
# "sample". Returns NULL when no other snapshot is installed. Newest is by
# natural order, so "3.10.0" is newer than "3.9.0" and "2026-07-07" is newer
# than "2026-01-01". Mirrors default_cache_version() in the Python package.
.default_cache_version <- function(source_db, source) {
  installed <- .snapshot_versions(source_db)
  installed <- installed[installed != "sample"]
  if (!length(installed)) {
    return(NULL)
  }
  dv <- source$default_version
  if (!is.null(dv) && dv %in% installed) {
    return(dv)
  }
  .newest_version(installed)
}

# Whether a source can build a snapshot with biobouncer_pull().
.has_builder <- function(source) {
  builder <- source$cache$builder
  !is.null(builder) && builder %in% names(.builders)
}

# Raise when cache mode is asked of a source that has no snapshot builder and no
# installed snapshot. Names the modes the source does support, since
# biobouncer_pull() cannot help.
.abort_no_cache_mode <- function(source_db, class) {
  modes <- .source_mode_list(.get_source(source_db))
  cli::cli_abort(
    c(
      "Cache mode is not available for {.val {source_db}}.",
      i = "This source has no snapshot to check against.",
      i = "Modes it supports: {.val {modes}}."
    ),
    class = class
  )
}

# Raise when cache mode has no version and no snapshot to default to. A source
# with no snapshot builder and nothing installed says cache mode is not
# available. Any other source names biobouncer_pull(), and when the bundled
# sample is installed it names version = "sample" too, since the sample is never
# used without asking.
.abort_no_default_snapshot <- function(source_db, source) {
  installed <- .snapshot_versions(source_db)
  if (!.has_builder(source) && !length(installed)) {
    .abort_no_cache_mode(source_db, "biobouncer_error_missing_version")
  }
  pull <- "Run {.code biobouncer_pull(\"{source_db}\")} to download one"
  hint <- if ("sample" %in% installed) {
    paste0(
      pull,
      ", or pass {.code version = \"sample\"} to use the small bundled sample."
    )
  } else {
    paste0(pull, ".")
  }
  cli::cli_abort(
    c("No snapshot of {.val {source_db}} is installed.", i = hint),
    class = "biobouncer_error_missing_snapshot"
  )
}

.snapshot_set <- function(source_db, version) {
  path <- .snapshot_file(source_db, version)
  if (is.na(path)) {
    available <- .snapshot_versions(source_db)
    has_builder <- .has_builder(.get_source(source_db))
    if (!length(available) && !has_builder) {
      .abort_no_cache_mode(source_db, "biobouncer_error_missing_snapshot")
    }
    cli::cli_abort(
      c(
        "No snapshot for {.val {source_db}} version {.val {version}}.",
        i = if (length(available)) {
          "Installed versions: {.val {available}}."
        } else {
          "No snapshots are installed for this source."
        },
        i = if (has_builder) {
          "Run {.code biobouncer_pull(\"{source_db}\")} to download one."
        }
      ),
      class = "biobouncer_error_missing_snapshot"
    )
  }
  .read_ids(path)
}

# Retired-id map for a snapshot version, read from the "<version>.retired.tsv"
# sidecar. Each non-blank line is "retired<TAB>successor", with an optional third
# field "alias"; the successor is the second tab field, or "" when absent.
# Returns a named character vector mapping retired id to successor, empty when
# the source has no sidecar. When any line names an alias, the "aliases"
# attribute lists those retired ids; every other retired id was replaced.
.snapshot_retired <- function(source_db, version) {
  path <- .retired_file(source_db, version)
  if (is.na(path)) {
    return(.empty_retired())
  }
  lines <- trimws(readLines(path, warn = FALSE, encoding = "UTF-8"))
  lines <- lines[nzchar(lines)]
  if (!length(lines)) {
    return(.empty_retired())
  }
  tab <- regexpr("\t", lines, fixed = TRUE)
  has_tab <- tab > 0L
  keys <- lines
  keys[has_tab] <- substr(lines[has_tab], 1L, tab[has_tab] - 1L)
  after <- rep("", length(lines))
  after[has_tab] <- substring(lines[has_tab], tab[has_tab] + 1L)
  successors <- sub("\t.*$", "", after)
  third <- ifelse(
    grepl("\t", after, fixed = TRUE),
    sub("\t.*$", "", sub("^[^\t]*\t", "", after)),
    ""
  )
  names(successors) <- keys
  aliases <- keys[trimws(third) == "alias"]
  if (length(aliases)) {
    attr(successors, "aliases") <- aliases
  }
  successors
}

# Cache-mode verdicts for a whole vector at once. Each distinct input is checked
# once and its verdict fanned back out in input order. An input with leading or
# trailing whitespace is invalid; its suggestion follows the trimmed value (see
# .trim_verdicts()). Returns list(valid, normalized, suggestion, kind, reason).
.cache_verdicts <- function(source, x, is_na, ids, retired = .empty_retired()) {
  uniq <- unique(x[!is_na])
  v <- .trim_verdicts(source, uniq, function(s) {
    .cache_core(source, s, ids, retired)
  })
  .fan_out(x, is_na, uniq, v)
}

# Cache-mode verdicts for distinct values with no surrounding whitespace. A
# well-formed id (one-letter HGVS included) whose base id is in the id set is
# valid, and its normalized form is the form given. Any other value is invalid
# with the suggestion and reason from .cache_suggestions(), which reads the
# base id of a well-formed value and the value itself otherwise.
.cache_core <- function(source, s, ids, retired) {
  canonical <- .canonical_form(source, s)
  wellformed <- !is.na(canonical)
  key <- s
  key[wellformed] <- .base_id(source, canonical[wellformed])
  valid <- wellformed & key %in% ids
  normalized <- rep(NA_character_, length(s))
  normalized[valid] <- canonical[valid]
  suggestion <- rep(NA_character_, length(s))
  kind <- rep(NA_character_, length(s))
  reason <- rep(NA_character_, length(s))
  open <- !valid
  if (any(open)) {
    sg <- .cache_suggestions(
      source,
      key[open],
      wellformed[open],
      ids,
      retired
    )
    suggestion[open] <- sg$suggestion
    kind[open] <- sg$kind
    reason[open] <- sg$reason
  }
  list(
    valid = valid,
    normalized = normalized,
    suggestion = suggestion,
    kind = kind,
    reason = reason
  )
}

# A retired-map successor as a suggestion: NA for an empty successor.
.successor_or_na <- function(successor) {
  successor <- unname(successor)
  successor[!nzchar(successor)] <- NA_character_
  successor
}

# The kind of each retired-map suggestion: "alias" for a retired id the sidecar
# names an alias, else "replaced", and NA where there is no suggestion.
.retired_kind <- function(old, suggestion, aliases) {
  kind <- ifelse(old %in% aliases, "alias", "replaced")
  kind[is.na(suggestion)] <- NA_character_
  kind
}

# Suggestions and their kinds for distinct values that are not valid. x is the
# value itself, or its base id when it is well-formed. For each x the suggestion
# is the first of these that applies:
#   1. x is in the retired map: its successor, kind "replaced" or "alias" (none
#      when it has no successor).
#   2. x is malformed and has a format repair f (the case, padding, or CURIE fix
#      pattern mode gives): f when its base id is in the id set, kind "format";
#      else the successor and kind of f's base id when that is retired.
#   3. The source sets suggest.case_insensitive: the successor of the retired
#      keys equal to x ignoring case, when they all point to one successor. The
#      kind is "alias" when every such key is an alias, else "replaced".
#   4. The nearest id by edit distance, when the source has a fuzzy config. A
#      guess equal to x ignoring case is kind "format", any other "nearest".
# The reason of a malformed x is "wrong_prefix" or "malformed" whatever the
# suggestion. A well-formed x is "not_current" when rule 1 or 3 matches,
# "malformed" when its only suggestion is a case fix (rule 4, kind "format"),
# and "not_found" otherwise, with or without a "nearest" guess. Returns
# list(suggestion, kind, reason). Mirrors cache_check() in the Python package.
.cache_suggestions <- function(source, x, wellformed, ids, retired) {
  out <- rep(NA_character_, length(x))
  kind <- rep(NA_character_, length(x))
  done <- rep(FALSE, length(x))
  reason <- rep("not_found", length(x))
  reason[!wellformed] <- .malformed_reason(source, x[!wellformed])
  keys <- names(retired)
  if (is.null(keys)) {
    keys <- character(0)
  }
  aliases <- attr(retired, "aliases")
  # A blank value has nothing to repair. Fuzzy matching would otherwise offer
  # any symbol within the edit distance of the empty string.
  done[!nzchar(x)] <- TRUE

  at <- match(ifelse(done, NA_character_, x), keys)
  hit <- !is.na(at)
  out[hit] <- .successor_or_na(retired[at[hit]])
  kind[hit] <- .retired_kind(x[hit], out[hit], aliases)
  done[hit] <- TRUE
  reason[hit & wellformed] <- "not_current"

  fix <- .suggest_many(source, ifelse(done | wellformed, NA_character_, x))
  fix_key <- .base_id(source, fix)
  current <- !is.na(fix) & fix_key %in% ids
  out[current] <- fix[current]
  kind[current] <- "format"
  done[current] <- TRUE
  at <- ifelse(done | is.na(fix), NA_integer_, match(fix_key, keys))
  hit <- !is.na(at)
  out[hit] <- .successor_or_na(retired[at[hit]])
  kind[hit] <- .retired_kind(fix_key[hit], out[hit], aliases)
  done[hit] <- TRUE

  if (
    isTRUE(source[["suggest"]]$case_insensitive) && length(keys) && !all(done)
  ) {
    open <- which(!done)
    lower_x <- tolower(x[open])
    lower_keys <- tolower(keys)
    near <- lower_keys %in% lower_x
    if (any(near)) {
      groups <- split(unname(retired[near]), lower_keys[near])
      single <- vapply(
        groups,
        function(g) {
          g <- unique(g)
          if (length(g) == 1L && nzchar(g)) g else NA_character_
        },
        character(1)
      )
      all_alias <- vapply(
        split(keys[near] %in% aliases, lower_keys[near]),
        all,
        logical(1)
      )
      slot <- match(lower_x, names(single))
      succ <- unname(single[slot])
      found <- !is.na(succ)
      out[open[found]] <- succ[found]
      kind[open[found]] <- ifelse(
        all_alias[names(single)[slot[found]]],
        "alias",
        "replaced"
      )
      done[open[found]] <- TRUE
      matched <- open[found]
      reason[matched[wellformed[matched]]] <- "not_current"
    }
  }

  if (!all(done)) {
    rest <- which(!done)
    guess <- .fuzzy_suggest_many(source, x[rest], ids)
    out[rest] <- guess
    kind[rest] <- ifelse(
      is.na(guess),
      NA_character_,
      ifelse(tolower(guess) == tolower(x[rest]), "format", "nearest")
    )
    # A case fix of a well-formed id makes it "malformed", which outranks
    # "not_found".
    case_fix <- rest[kind[rest] %in% "format" & wellformed[rest]]
    reason[case_fix] <- "malformed"
  }
  list(suggestion = out, kind = kind, reason = reason)
}

#' Snapshot cache directory
#'
#' The directory where downloaded snapshots are stored. Set the environment
#' variable `BIOBOUNCER_CACHE_DIR` to override the default.
#'
#' @return A path to the cache directory.
#' @examples
#' biobouncer_cache_dir()
#' @export
biobouncer_cache_dir <- function() {
  override <- Sys.getenv("BIOBOUNCER_CACHE_DIR", unset = "")
  if (nzchar(override)) {
    return(override)
  }
  tools::R_user_dir("biobouncer", which = "cache")
}

#' List installed snapshots
#'
#' Reports snapshots available for `cache` mode, both downloaded ones in the
#' cache directory and the small bundled samples.
#'
#' @return A [tibble][tibble::tibble] with columns `source`, `version`,
#'   `n_ids`, and `location` (`"cache"` or `"bundled"`).
#' @examples
#' biobouncer_snapshots()
#' @export
biobouncer_snapshots <- function() {
  locations <- list(
    cache = biobouncer_cache_dir(),
    bundled = .bundled_snapshots_dir()
  )
  rows <- list()
  for (loc in names(locations)) {
    base <- locations[[loc]]
    if (!nzchar(base) || !dir.exists(base)) {
      next
    }
    files <- list.files(
      base,
      pattern = "\\.txt(\\.gz)?$",
      recursive = TRUE,
      full.names = TRUE
    )
    for (path in files) {
      rows[[length(rows) + 1L]] <- data.frame(
        source = basename(dirname(path)),
        version = sub("\\.txt(\\.gz)?$", "", basename(path)),
        n_ids = length(.read_ids(path)),
        location = loc,
        stringsAsFactors = FALSE
      )
    }
  }
  if (!length(rows)) {
    return(tibble::tibble(
      source = character(0),
      version = character(0),
      n_ids = integer(0),
      location = character(0)
    ))
  }
  tibble::as_tibble(do.call(rbind, rows))
}

.sanitize_version <- function(raw) {
  raw <- sub("^releases/", "", trimws(raw))
  gsub("[^A-Za-z0-9._-]", "-", raw)
}

# Reject a caller-supplied version that could traverse the filesystem. The
# version is interpolated into a snapshot filename, so a value that holds a path
# separator or ".." is refused: it could read or write outside the per-source
# snapshot folder. Normal versions such as "sample" or a dated "2026-07-07" pass
# unchanged. Mirrors _validate_version() in Python.
.validate_version <- function(version) {
  if (
    length(version) != 1 ||
      is.na(version) ||
      !nzchar(version) ||
      grepl("/", version, fixed = TRUE) ||
      grepl("\\", version, fixed = TRUE) ||
      grepl("..", version, fixed = TRUE)
  ) {
    cli::cli_abort(
      "Invalid snapshot version: {.val {version}}.",
      class = "biobouncer_error_invalid_version"
    )
  }
  version
}

# The first value of `tag` in each [Term] stanza, aligned with `stanzas`, or NA
# for a stanza without it.
.obo_first <- function(tag, tags, values, stanza, stanzas) {
  w <- which(tags == tag)
  first <- w[!duplicated(stanza[w])]
  values[first][match(stanzas, stanza[first])]
}

# Extract (version, ids, retired) from OBO lines. Only [Term] stanzas are read;
# [Typedef] and other stanzas are ignored. A term whose id matches the pattern is
# current unless it has "is_obsolete: true". An obsolete term goes to the
# retired map with its first replaced_by as the successor, or with an empty
# successor when it has none. Each alt_id of a current term maps to that term,
# and each alt_id of an obsolete term maps to the term's successor when it has
# one. Retired keys match the pattern and are never current ids. Mirrors
# parse_obo() in the Python package.
.parse_obo <- function(lines, pattern) {
  version <- NA_character_
  dv <- grep("^data-version:", lines, value = TRUE)
  if (length(dv)) {
    version <- .sanitize_version(sub("^data-version:", "", dv[1]))
  }
  header <- grepl("^\\s*\\[[^]]*\\]\\s*$", lines)
  stanza <- cumsum(header)
  kind <- c(NA_character_, trimws(lines[header]))[stanza + 1L]
  in_term <- !header & kind %in% "[Term]" & grepl(":", lines, fixed = TRUE)
  stanza <- stanza[in_term]
  tags <- trimws(sub(":.*$", "", lines[in_term]))
  # A value ends at a " !" comment, as in "is_a: GO:0008150 ! biological_process".
  values <- trimws(sub("\\s+!.*$", "", sub("^[^:]*:", "", lines[in_term])))

  stanzas <- unique(stanza)
  term_id <- .obo_first("id", tags, values, stanza, stanzas)
  successor <- .obo_first("replaced_by", tags, values, stanza, stanzas)
  successor[is.na(successor)] <- ""
  obsolete <- stanzas %in% stanza[tags == "is_obsolete" & values == "true"]
  keep <- !is.na(term_id) & .matches(pattern, term_id)

  ids <- sort(unique(term_id[keep & !obsolete]), method = "radix")

  alt <- which(tags == "alt_id")
  owner <- match(stanza[alt], stanzas)
  alt_id <- values[alt]
  alt_ok <- keep[owner] & .matches(pattern, alt_id)
  alt_current <- alt_ok & !obsolete[owner]
  alt_moved <- alt_ok & obsolete[owner] & nzchar(successor[owner])

  old <- c(
    term_id[keep & obsolete],
    alt_id[alt_current],
    alt_id[alt_moved]
  )
  new <- c(
    successor[keep & obsolete],
    term_id[owner[alt_current]],
    successor[owner[alt_moved]]
  )
  first <- !duplicated(old) & !(old %in% ids)
  old <- old[first]
  new <- new[first]
  ord <- sort.list(old, method = "radix")
  retired <- new[ord]
  names(retired) <- old[ord]

  list(
    version = if (is.na(version) || !nzchar(version)) NULL else version,
    ids = ids,
    retired = if (length(retired)) retired else .empty_retired()
  )
}

# Empty retired map: a named character vector with no entries.
.empty_retired <- function() {
  out <- character(0)
  names(out) <- character(0)
  out
}

# Split an HGNC multi-value field on "|", trimming surrounding quotes and spaces.
.split_pipe <- function(field) {
  field <- gsub('^"|"$', "", trimws(field))
  if (!nzchar(field)) {
    return(character(0))
  }
  toks <- gsub('^"|"$', "", trimws(strsplit(field, "|", fixed = TRUE)[[1]]))
  toks[nzchar(toks)]
}

# Extract (version, approved ids, retired map, aliases) from an HGNC
# complete-set TSV. Mirrors parse_hgnc_tsv() in the Python package exactly: the
# approved set is every "symbol" with status "Approved" that matches the
# pattern; the retired map sends a previous or alias symbol to its approved
# successor, a previous symbol wins over an alias, an approved symbol is never
# retired, and an ambiguous mapping is dropped. aliases lists the retired keys
# that came from alias_symbol and are not a previous symbol, so their
# suggestions get kind "alias". Everything is sorted by code point (radix) so
# the two languages write byte-identical snapshots.
.parse_hgnc_tsv <- function(lines, pattern) {
  if (!length(lines)) {
    return(list(
      version = NULL,
      ids = character(0),
      retired = .empty_retired(),
      aliases = character(0)
    ))
  }
  header <- strsplit(lines[1], "\t", fixed = TRUE)[[1]]
  c_symbol <- match("symbol", header)
  c_status <- match("status", header)
  if (is.na(c_symbol) || is.na(c_status)) {
    cli::cli_abort(
      "HGNC TSV is missing the {.field symbol} or {.field status} column."
    )
  }
  c_prev <- match("prev_symbol", header)
  c_alias <- match("alias_symbol", header)

  data <- lines[-1]
  data <- data[nzchar(trimws(data))]
  fields_list <- strsplit(data, "\t", fixed = TRUE)
  col <- function(i) {
    vapply(
      fields_list,
      function(f) if (length(f) >= i) f[i] else NA_character_,
      character(1)
    )
  }
  symbol <- trimws(col(c_symbol))
  status <- trimws(col(c_status))
  ok <- !is.na(symbol) & nzchar(symbol) & !is.na(status) & status == "Approved"
  ok[ok] <- .matches(pattern, symbol[ok])
  approved <- sort(unique(symbol[ok]), method = "radix")

  prev_map <- list()
  alias_map <- list()
  for (j in which(ok)) {
    sym <- symbol[j]
    fields <- fields_list[[j]]
    if (!is.na(c_prev) && length(fields) >= c_prev) {
      for (old in .split_pipe(fields[c_prev])) {
        prev_map[[old]] <- unique(c(prev_map[[old]], sym))
      }
    }
    if (!is.na(c_alias) && length(fields) >= c_alias) {
      for (old in .split_pipe(fields[c_alias])) {
        alias_map[[old]] <- unique(c(alias_map[[old]], sym))
      }
    }
  }

  keys <- sort(unique(c(names(prev_map), names(alias_map))), method = "radix")
  keys <- keys[nzchar(keys) & !(keys %in% approved)]
  if (length(keys)) {
    keys <- keys[.matches(pattern, keys)]
  }
  retired_keys <- character(0)
  retired_vals <- character(0)
  aliases <- character(0)
  for (old in keys) {
    targets <- if (!is.null(prev_map[[old]])) {
      prev_map[[old]]
    } else {
      alias_map[[old]]
    }
    if (length(targets) == 1L) {
      retired_keys <- c(retired_keys, old)
      retired_vals <- c(retired_vals, targets)
      if (is.null(prev_map[[old]])) {
        aliases <- c(aliases, old)
      }
    }
  }
  names(retired_vals) <- retired_keys
  list(
    version = NULL,
    ids = approved,
    retired = retired_vals,
    aliases = aliases
  )
}

# Snapshot builders, keyed by the source's cache$builder. Each has
# url(source, version) and build(lines, source) -> list(version, ids, retired),
# plus aliases (the retired ids written with the alias kind) when the builder
# finds any. Mirrors the Python _BUILDERS registry.
.builders <- list(
  obo = list(
    url = function(source, version) source$cache$obo_url,
    build = function(lines, source) .parse_obo(lines, source$pattern)
  ),
  hgnc_tsv = list(
    url = function(source, version) {
      template <- source$cache$tsv_url
      resolved <- if (!is.null(version)) version else source$default_version
      if (grepl("{version}", template, fixed = TRUE)) {
        gsub("{version}", resolved, template, fixed = TRUE)
      } else {
        template
      }
    },
    build = function(lines, source) .parse_hgnc_tsv(lines, source$pattern)
  )
)

# The sidecar lines for a retired map, sorted by retired id. Each line is
# "retired<TAB>successor"; an alias gets a third field, "alias". A replaced id
# has no third field. Mirrors retired_lines() in the Python package.
.retired_lines <- function(retired, aliases = character(0)) {
  keys <- sort(names(retired), method = "radix")
  lines <- paste(keys, unname(retired[keys]), sep = "\t")
  alias <- keys %in% aliases
  lines[alias] <- paste0(lines[alias], "\talias")
  lines
}

# Raise for a snapshot download that failed or held no identifiers. Nothing is
# written to the cache directory in either case.
.abort_download <- function(url, reason) {
  cli::cli_abort(
    c(
      "Snapshot download failed for {.url {url}}.",
      i = "{reason}",
      i = "No snapshot was written."
    ),
    class = "biobouncer_error_remote"
  )
}

#' Download a snapshot for cache mode
#'
#' Dispatches on the source's `cache$builder`: `obo` fetches the ontology
#' release, `hgnc_tsv` fetches the HGNC complete set. Identifiers that match the
#' source pattern are written to the cache directory as a snapshot, and a
#' retired-id map, when the builder produces one, to the matching
#' `<version>.retired.tsv` sidecar. An OBO version defaults to the ontology's own
#' data-version; an HGNC version defaults to the source's `default_version`.
#'
#' An OBO snapshot leaves out obsolete terms. The retired map sends an obsolete
#' term to its `replaced_by` successor (or to no successor when it has none), and
#' each `alt_id` to its primary term.
#'
#' An HGNC retired map sends a previous symbol or an alias symbol to the one
#' approved symbol it belongs to, and leaves out a symbol that belongs to more
#' than one. An alias line carries a third field, `alias`, so a check against the
#' snapshot gives its suggestion the kind `"alias"`.
#'
#' A download that fails, or that holds no identifiers (such as an HTML error
#' page), raises an error of class `biobouncer_error_remote` and writes nothing.
#'
#' @param source_db Source key, for example `"mondo"`.
#' @param version Snapshot version label. Defaults to the builder's own version.
#' @param quiet Suppress progress messages.
#' @return The path to the written snapshot, invisibly.
#' @seealso [biobouncer_snapshots()], [check_id()].
#' @examples
#' \dontrun{
#' # Downloads a full snapshot into the cache directory (needs a network).
#' biobouncer_pull("mondo")
#' }
#' @export
biobouncer_pull <- function(source_db, version = NULL, quiet = FALSE) {
  source <- .get_source(source_db)
  if (!is.null(version)) {
    .validate_version(as.character(version))
  }
  cache <- source$cache
  builder <- if (is.null(cache) || is.null(cache$builder)) {
    NULL
  } else {
    .builders[[cache$builder]]
  }
  if (is.null(builder)) {
    cli::cli_abort(
      "No snapshot builder is available for {.val {source_db}}.",
      class = "biobouncer_error_no_builder"
    )
  }
  url <- builder$url(source, version)
  tmp <- tempfile()
  on.exit(unlink(tmp), add = TRUE)
  if (!quiet) {
    cli::cli_inform("Downloading {.url {url}} ...")
  }
  tryCatch(
    utils::download.file(
      url,
      tmp,
      quiet = quiet,
      mode = "wb",
      headers = c("User-Agent" = .remote_user_agent())
    ),
    error = function(e) {
      .abort_download(url, conditionMessage(e))
    }
  )
  built <- builder$build(
    readLines(tmp, warn = FALSE, encoding = "UTF-8"),
    source
  )
  # A page that is not the expected file (an HTML error page, an empty reply)
  # builds no ids. Writing it would make an empty snapshot the default version,
  # so it fails like a failed download and nothing is written.
  if (!length(built$ids)) {
    .abort_download(url, "The download held no identifiers.")
  }
  version <- if (!is.null(version)) {
    as.character(version)
  } else if (!is.null(built$version)) {
    built$version
  } else {
    source$default_version
  }
  if (is.null(version) || !nzchar(version)) {
    cli::cli_abort(
      "Could not determine a version for {.val {source_db}}; pass {.arg version}.",
      class = "biobouncer_error_missing_version"
    )
  }
  dest_dir <- file.path(biobouncer_cache_dir(), source_db)
  dir.create(dest_dir, recursive = TRUE, showWarnings = FALSE)
  dest <- file.path(dest_dir, paste0(version, ".txt"))
  .atomic_write_lines(built$ids, dest)
  retired <- built$retired
  if (length(retired)) {
    .atomic_write_lines(
      .retired_lines(retired, built$aliases),
      file.path(dest_dir, paste0(version, ".retired.tsv"))
    )
  }
  if (!quiet) {
    cli::cli_inform("Wrote {length(built$ids)} ids to {.file {dest}}.")
  }
  invisible(dest)
}
