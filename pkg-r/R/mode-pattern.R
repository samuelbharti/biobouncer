# Pattern mode: offline, deterministic checks against a source regex.
# Full-string PCRE anchors (\A ... \z) match Python's re.fullmatch element for
# element, given ASCII character classes in the shared patterns.

.full_pattern <- function(pattern) {
  paste0("\\A(?:", pattern, ")\\z")
}

.matches <- function(pattern, x) {
  grepl(.full_pattern(pattern), x, perl = TRUE)
}

.zero_pad <- function(local, width) {
  paste0(strrep("0", pmax(0L, width - nchar(local))), local)
}

# A repair candidate for each element of x, or NA: a wrong-case or unpadded
# form that maps to a valid id. An NA element stays NA. Vectorized, so a column
# is folded and matched in one pass, not one regex call per element.
.suggest_many <- function(source, x) {
  out <- rep(NA_character_, length(x))
  pos <- which(!is.na(x))
  if (length(pos) == 0L) {
    return(out)
  }
  s <- x[pos]
  candidate <- s
  curie <- source$curie
  norm <- source$normalize
  if (!is.null(curie)) {
    prefix <- curie$prefix
    pad_to <- curie$pad_to
    idx <- regexpr(":", s, fixed = TRUE)
    has_sep <- idx > 0L
    head <- ifelse(has_sep, substr(s, 1L, idx - 1L), prefix)
    local <- substring(s, idx + 1L)
    if (!is.null(pad_to)) {
      digits <- grepl("^[0-9]+$", local)
      local[digits] <- .zero_pad(local[digits], pad_to)
    }
    hit <- toupper(head) == toupper(prefix)
    candidate[hit] <- paste0(prefix, ":", local[hit])
  } else if (
    !is.null(norm) && !is.null(norm$case) && norm$case %in% c("upper", "lower")
  ) {
    fold <- if (identical(norm$case, "upper")) toupper else tolower
    candidate <- fold(s)
    # A literal prefix keeps the spelling the spec gives it; only the rest folds.
    prefix <- norm$keep_prefix
    if (!is.null(prefix)) {
      has_prefix <- startsWith(tolower(s), tolower(prefix))
      rest <- substring(s[has_prefix], nchar(prefix) + 1L)
      candidate[has_prefix] <- paste0(prefix, fold(rest))
    }
  }
  good <- candidate != s
  good[good] <- .matches(source$pattern, candidate[good])
  out[pos[good]] <- candidate[good]
  out
}

# Species code between ENS and the feature letter for an Ensembl stable id, or
# NA when the string is not an Ensembl stable id. Human ids yield "".
.ensembl_id_prefix <- function(id) {
  m <- regmatches(id, regexec("^ENS([A-Z]*)[EFGPT][0-9]{11}$", id))[[1]]
  if (length(m) == 2L) m[2L] else NA_character_
}

# Expected species prefix for the requested species, or NULL when the species
# is not in the map. Matches by name or by NCBI taxon id. The taxon branch only
# fires for a numeric species, mirroring Python's `entry["taxon"] == species`
# where an int never equals a string: a string like "9606" is not treated as a
# taxon here (only a name), so R and Python agree.
.ensembl_species_prefix <- function(species_block, species) {
  for (entry in species_block$map) {
    if (
      identical(as.character(entry$name), as.character(species)) ||
        (is.numeric(species) && isTRUE(entry$taxon == species))
    ) {
      return(entry$prefix)
    }
  }
  NULL
}

# For each id, TRUE unless the source is species-aware, the id is an Ensembl
# stable id, the requested species is in the map, and the id's species code does
# not match. An NA id is TRUE. Vectorized, so a column is checked with one regex
# pass, not one call per element.
.species_ok_many <- function(source, ids, species) {
  ok <- rep(TRUE, length(ids))
  if (is.null(species)) {
    return(ok)
  }
  # Use [[ ]] to avoid partial matching against a "species_aware" key.
  species_block <- source[["species"]]
  if (
    is.null(species_block) ||
      !identical(species_block$scheme, "ensembl_prefix")
  ) {
    return(ok)
  }
  expected <- .ensembl_species_prefix(species_block, species)
  if (is.null(expected)) {
    return(ok)
  }
  shape <- "^ENS([A-Z]*)[EFGPT][0-9]{11}$"
  stable <- !is.na(ids) & grepl(shape, ids, perl = TRUE)
  ok[stable] <- sub(shape, "\\1", ids[stable], perl = TRUE) == expected
  ok
}

# The single-id form of .species_ok_many().
.species_ok <- function(source, id, species) {
  .species_ok_many(source, id, species)
}

# Shape-only verdicts: valid when the string is well-formed for the source. When
# a species is given, a well-formed id whose species does not match is invalid.
.pattern_verdicts <- function(source, x, is_na, species = NULL) {
  n <- length(x)
  base_match <- rep(NA, n)
  base_match[!is_na] <- .matches(source$pattern, x[!is_na])
  species_ok <- .species_ok_many(source, x, species)
  valid <- base_match & species_ok
  normalized <- rep(NA_character_, n)
  normalized[valid %in% TRUE] <- x[valid %in% TRUE]
  probe <- ifelse(base_match %in% FALSE, x, NA_character_)
  suggestion <- .suggest_many(source, probe)
  suggestion[!.species_ok_many(source, suggestion, species)] <- NA_character_
  list(valid = valid, normalized = normalized, suggestion = suggestion)
}
