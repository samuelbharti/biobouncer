# Pattern mode: offline, deterministic checks against a source regex.
# Full-string PCRE anchors (\A ... \z) match Python's re.fullmatch element for
# element, given ASCII character classes in the shared patterns.
#
# Every suggestion carries a kind that says where it came from: "format" for the
# same id written differently, "replaced" for a retired id and its successor,
# "alias" for an alias of one approved symbol, and "nearest" for an
# edit-distance guess. Pattern mode only makes "format" suggestions.
#
# Every invalid verdict also carries a reason that says why it failed, and a
# valid one has none. When several reasons apply, the first in .reasons wins:
# "wrong_prefix" (a CURIE of another source), "malformed" (not the source's
# shape, including surrounding whitespace and anything a "format" suggestion
# fixes), "species_mismatch", "not_current" (retired, obsolete, merged,
# secondary, withdrawn, or an alias), then "not_found". Pattern mode gives only
# the first three.

# The reason codes in precedence order: when several apply, the first wins.
.reasons <- c(
  "wrong_prefix",
  "malformed",
  "species_mismatch",
  "not_current",
  "not_found"
)

# The head of a CURIE: a letter, then letters, digits, dots, or hyphens.
.curie_head <- "[A-Za-z][A-Za-z0-9.-]*"

.full_pattern <- function(pattern) {
  paste0("\\A(?:", pattern, ")\\z")
}

.matches <- function(pattern, x) {
  grepl(.full_pattern(pattern), x, perl = TRUE)
}

.zero_pad <- function(local, width) {
  paste0(strrep("0", pmax(0L, width - nchar(local))), local)
}

# Leading and trailing whitespace that makes an input invalid: the Unicode
# White_Space characters plus U+FEFF (a byte order mark), 26 code points. Python
# and JavaScript strip the same set. U+200B (zero-width space) is not in it.
.whitespace_codes <- c(
  0x09:0x0D,
  0x20,
  0x85,
  0xA0,
  0x1680,
  0x2000:0x200A,
  0x2028,
  0x2029,
  0x202F,
  0x205F,
  0x3000,
  0xFEFF
)

# The whitespace set as a regex character class. The class holds the characters
# themselves, so the pattern is UTF-8 and PCRE reads the input as UTF-8.
.whitespace_class <- paste0("[", intToUtf8(.whitespace_codes), "]")

# x without leading or trailing whitespace (see .whitespace_codes). NA stays NA.
.trim_id <- function(x) {
  trimws(x, which = "both", whitespace = .whitespace_class)
}

# Escape the regex metacharacters in each string, so it matches literally.
.regex_escape <- function(x) {
  gsub("([][{}()*+?.\\\\^$|])", "\\\\\\1", x, perl = TRUE)
}

# The three-letter form of each one-letter HGVS protein description in x. Each
# element matches the block's one-letter pattern. The reference part, up to the
# first colon, is kept as written (a gene in brackets is not converted). In the
# description after "p.", each residue token is replaced through the block's
# codes table in one left-to-right pass, longest token first, so "Ter" is read
# as one token and not as threonine. Digits, "_", brackets, and the lowercase
# keywords (del, dup, ins, delins, fs) are left alone.
.three_letter <- function(block, x) {
  codes <- unlist(block$codes)
  keys <- names(codes)
  ord <- order(-nchar(keys), keys, method = "radix")
  token <- paste(.regex_escape(keys[ord]), collapse = "|")
  colon <- regexpr(":", x, fixed = TRUE)
  ref <- substr(x, 1L, colon - 1L)
  body <- substring(x, colon + 3L)
  hits <- gregexpr(token, body, perl = TRUE)
  regmatches(body, hits) <- lapply(
    regmatches(body, hits),
    function(t) unname(codes[t])
  )
  paste0(ref, ":p.", body)
}

# The normalized form of each element of x when it is a valid shape, else NA. An
# input that matches the source pattern is its own normalized form. An HGVS
# protein description in one-letter codes normalizes to the three-letter form.
.canonical_form <- function(source, x) {
  out <- rep(NA_character_, length(x))
  ok <- !is.na(x)
  hit <- ok
  hit[ok] <- .matches(source$pattern, x[ok])
  out[hit] <- x[hit]
  block <- source[["protein_one_letter"]]
  if (!is.null(block)) {
    rest <- ok & !hit
    rest[rest] <- .matches(block$pattern, x[rest])
    out[rest] <- .three_letter(block, x[rest])
  }
  out
}

# The id that cache and remote modes look up for each well-formed id. A source
# with a base_id$strip rule drops the first match of that regex, so a versioned
# Ensembl id or a UniProt isoform looks up its base record. Any other id is its
# own base. NA stays NA.
.base_id <- function(source, x) {
  strip <- source[["base_id"]]$strip
  if (is.null(strip)) {
    return(x)
  }
  sub(strip, "", x, perl = TRUE)
}

# Each element of s with a listed IRI base removed, and whether one was. A base
# matches in http or https, whichever scheme the spec writes, and only when
# something follows it. The first listed base that matches wins.
.strip_iri <- function(bases, s) {
  rest <- s
  from_iri <- rep(FALSE, length(s))
  for (base in bases) {
    sep <- regexpr("://", base, fixed = TRUE)
    tail <- if (sep > 0L) substring(base, sep + 3L) else base
    for (scheme in c("http://", "https://")) {
      full <- paste0(scheme, tail)
      hit <- !from_iri & nchar(s) > nchar(full) & startsWith(s, full)
      rest[hit] <- substring(s[hit], nchar(full) + 1L)
      from_iri[hit] <- TRUE
    }
  }
  list(rest = rest, from_iri = from_iri)
}

# The canonical CURIE for another spelling of each element of s (none NA), or
# NA. Accepted spellings: a prefix in any case, the prefix or one of
# alt_prefixes followed by ":" or "_", an IRI under one of iri_bases with a
# PREFIX_LOCAL or PREFIX:LOCAL tail, and (outside an IRI) a bare local id. A
# digit-only local id is zero-padded to pad_to. The local id is tried as
# written, then upper case, then lower case, and the first candidate that
# matches the pattern wins.
.curie_suggest_many <- function(source, s) {
  curie <- source$curie
  prefix <- curie$prefix
  heads <- tolower(c(prefix, unlist(curie$alt_prefixes)))
  iri <- .strip_iri(unlist(curie$iri_bases), s)
  rest <- iri$rest
  cut <- regexpr("[:_]", rest, perl = TRUE)
  no_sep <- cut < 0L
  head <- rep(prefix, length(s))
  local <- rest
  head[!no_sep] <- substr(rest[!no_sep], 1L, cut[!no_sep] - 1L)
  local[!no_sep] <- substring(rest[!no_sep], cut[!no_sep] + 1L)
  open <- !(no_sep & iri$from_iri) & tolower(head) %in% heads
  pad_to <- curie$pad_to
  if (!is.null(pad_to)) {
    digits <- grepl("^[0-9]+$", local, perl = TRUE)
    local[digits] <- .zero_pad(local[digits], as.integer(pad_to))
  }
  out <- rep(NA_character_, length(s))
  for (form in list(local, toupper(local), tolower(local))) {
    candidate <- paste0(prefix, ":", form)
    try_it <- open & is.na(out) & candidate != s
    try_it[try_it] <- .matches(source$pattern, candidate[try_it])
    out[try_it] <- candidate[try_it]
  }
  out
}

# Whether each element of s is a CURIE whose prefix belongs to another source.
# Only a source with a curie block reads prefixes. Each element is a trimmed
# input, not NA, that does not match the pattern. After one of iri_bases is
# removed, the value splits at its first ":" (or, inside such an IRI, its first
# ":" or "_", as an OBO PURL tail writes it). The part before is the prefix: a
# letter, then letters, digits, dots, or hyphens. The part after is not empty
# and does not start with "/", so an unlisted IRI such as http://example.org/x
# is not read as the prefix "http". The input is a foreign CURIE when that
# prefix is neither prefix nor one of alt_prefixes, ignoring case, and the part
# after it does not start with one of them and a ":" or "_". So a namespace in
# front of this source's own id, as in obo:MONDO_0005148, is not read as
# another source.
.foreign_prefix_many <- function(source, s) {
  out <- rep(FALSE, length(s))
  curie <- source$curie
  if (is.null(curie) || !length(s)) {
    return(out)
  }
  heads <- tolower(c(curie$prefix, unlist(curie$alt_prefixes)))
  iri <- .strip_iri(unlist(curie$iri_bases), s)
  rest <- iri$rest
  cut <- as.integer(regexpr(":", rest, fixed = TRUE))
  cut[iri$from_iri] <- as.integer(
    regexpr("[:_]", rest[iri$from_iri], perl = TRUE)
  )
  open <- cut > 0L
  head <- substr(rest[open], 1L, cut[open] - 1L)
  local <- substring(rest[open], cut[open] + 1L)
  inner <- as.integer(regexpr("[:_]", local, perl = TRUE))
  own <- inner > 1L & tolower(substr(local, 1L, inner - 1L)) %in% heads
  out[open] <- nzchar(local) &
    !startsWith(local, "/") &
    .matches(.curie_head, head) &
    !(tolower(head) %in% heads) &
    !own
  out
}

# The reason for each element of s that is not a well-formed id as given (it
# has surrounding whitespace or does not match the pattern). The reason is
# "wrong_prefix" when the trimmed value is a CURIE of another source, else
# "malformed". No element is NA.
.malformed_reason <- function(source, s) {
  trimmed <- .trim_id(s)
  foreign <- is.na(.canonical_form(source, trimmed))
  foreign[foreign] <- .foreign_prefix_many(source, trimmed[foreign])
  out <- rep("malformed", length(s))
  out[foreign] <- "wrong_prefix"
  out
}

# A format repair for each element of x, or NA: another spelling of the id that
# matches the pattern. A source with a curie block repairs through it; otherwise
# a normalize block folds the case. An NA element stays NA. Surrounding
# whitespace is handled by the callers, which trim first. Vectorized, so a
# column is folded and matched in one pass, not one regex call per element.
.suggest_many <- function(source, x) {
  out <- rep(NA_character_, length(x))
  pos <- which(!is.na(x))
  if (length(pos) == 0L) {
    return(out)
  }
  s <- x[pos]
  if (!is.null(source$curie)) {
    out[pos] <- .curie_suggest_many(source, s)
    return(out)
  }
  norm <- source$normalize
  if (
    is.null(norm) || is.null(norm$case) || !norm$case %in% c("upper", "lower")
  ) {
    return(out)
  }
  fold <- if (identical(norm$case, "upper")) toupper else tolower
  candidate <- fold(s)
  # A literal prefix keeps the spelling the spec gives it; only the rest folds.
  prefix <- norm$keep_prefix
  if (!is.null(prefix)) {
    has_prefix <- startsWith(tolower(s), tolower(prefix))
    rest <- substring(s[has_prefix], nchar(prefix) + 1L)
    candidate[has_prefix] <- paste0(prefix, fold(rest))
  }
  good <- candidate != s
  good[good] <- .matches(source$pattern, candidate[good])
  out[pos[good]] <- candidate[good]
  out
}

# Species code between ENS and the feature letter for an Ensembl stable id, or
# NA when the string is not an Ensembl stable id. Human ids yield "". The id is
# a base id, with no version.
.ensembl_id_prefix <- function(id) {
  m <- regmatches(id, regexec("^ENS([A-Z]*)[EFGPT][0-9]{11}$", id))[[1]]
  if (length(m) == 2L) m[2L] else NA_character_
}

# The species map entry for a canonical species name, or NULL. Use [[ ]] to
# avoid partial matching against a "species_aware" key.
.species_entry <- function(source, species) {
  if (is.null(species)) {
    return(NULL)
  }
  for (entry in source[["species"]]$map) {
    if (identical(entry$name, species)) {
      return(entry)
    }
  }
  NULL
}

# For each id, TRUE unless a species is given, the source uses the
# ensembl_prefix scheme, the id's base id is an Ensembl stable id, and its
# species code does not match. species is a canonical name from the source's
# species map (see .resolve_species()). An NA id is TRUE. Vectorized, so a
# column is checked with one regex pass, not one call per element.
.species_ok_many <- function(source, ids, species) {
  ok <- rep(TRUE, length(ids))
  entry <- .species_entry(source, species)
  if (is.null(entry)) {
    return(ok)
  }
  if (!identical(source[["species"]]$scheme, "ensembl_prefix")) {
    return(ok)
  }
  base <- .base_id(source, ids)
  shape <- "^ENS([A-Z]*)[EFGPT][0-9]{11}$"
  stable <- !is.na(base) & grepl(shape, base, perl = TRUE)
  ok[stable] <- sub(shape, "\\1", base[stable], perl = TRUE) == entry$prefix
  ok
}

# The single-id form of .species_ok_many().
.species_ok <- function(source, id, species) {
  .species_ok_many(source, id, species)
}

# Verdicts for distinct values, applying the whitespace rule around a check.
# core() takes values with no surrounding whitespace and returns list(valid,
# normalized, suggestion, kind, reason). A value with leading or trailing
# whitespace is invalid: when its trimmed value is valid, the suggestion is that
# value's normalized form, kind "format"; otherwise it keeps the trimmed value's
# own suggestion and kind. Its reason is "wrong_prefix" or "malformed" (see
# .malformed_reason()), whatever the trimmed value's verdict.
.trim_verdicts <- function(source, uniq, core) {
  trimmed <- .trim_id(uniq)
  padded <- trimmed != uniq
  probe <- unique(c(uniq[!padded], trimmed[padded]))
  v <- core(probe)
  at <- match(trimmed, probe)
  valid <- v$valid[at]
  normalized <- v$normalized[at]
  suggestion <- v$suggestion[at]
  kind <- v$kind[at]
  reason <- v$reason[at]
  fixed <- padded & valid
  suggestion[fixed] <- normalized[fixed]
  kind[fixed] <- "format"
  valid[padded] <- FALSE
  normalized[padded] <- NA_character_
  reason[padded] <- .malformed_reason(source, uniq[padded])
  list(
    valid = valid,
    normalized = normalized,
    suggestion = suggestion,
    kind = kind,
    reason = reason
  )
}

# Fan per-distinct-value verdicts back out to every element of x, in input
# order. An NA element stays NA in every column.
.fan_out <- function(x, is_na, uniq, v) {
  n <- length(x)
  out <- list(
    valid = rep(NA, n),
    normalized = rep(NA_character_, n),
    suggestion = rep(NA_character_, n),
    kind = rep(NA_character_, n),
    reason = rep(NA_character_, n)
  )
  pos <- which(!is_na)
  slot <- match(x[pos], uniq)
  for (field in names(out)) {
    out[[field]][pos] <- v[[field]][slot]
  }
  out
}

# Shape-only verdicts for values with no surrounding whitespace. A value that
# matches the pattern (or the one-letter HGVS pattern) is valid unless its
# species does not match, which makes it "species_mismatch". Any other value is
# invalid, "wrong_prefix" or "malformed", with its format repair as the
# suggestion when the repair matches the species.
.pattern_core <- function(source, s, species) {
  canonical <- .canonical_form(source, s)
  wellformed <- !is.na(canonical)
  valid <- wellformed & .species_ok_many(source, canonical, species)
  normalized <- rep(NA_character_, length(s))
  normalized[valid] <- canonical[valid]
  suggestion <- .suggest_many(source, ifelse(wellformed, NA_character_, s))
  suggestion[!.species_ok_many(source, suggestion, species)] <- NA_character_
  kind <- ifelse(is.na(suggestion), NA_character_, "format")
  reason <- rep(NA_character_, length(s))
  reason[wellformed & !valid] <- "species_mismatch"
  reason[!wellformed] <- .malformed_reason(source, s[!wellformed])
  list(
    valid = valid,
    normalized = normalized,
    suggestion = suggestion,
    kind = kind,
    reason = reason
  )
}

# Pattern-mode verdicts for a whole vector. Each distinct input is checked once
# and its verdict fanned back out in input order. When a species is given, a
# well-formed id whose species does not match is invalid.
.pattern_verdicts <- function(source, x, is_na, species = NULL) {
  uniq <- unique(x[!is_na])
  v <- .trim_verdicts(source, uniq, function(s) {
    .pattern_core(source, s, species)
  })
  .fan_out(x, is_na, uniq, v)
}
