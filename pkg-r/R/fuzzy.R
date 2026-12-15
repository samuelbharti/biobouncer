# Fuzzy "did you mean" suggestions by bounded edit distance. Used only in cache
# and existence modes, where a local set of valid ids is available. Specified to
# match _fuzzy.py exactly: Levenshtein with unit costs, the nearest candidate
# within the configured distance, ties broken by the code-point-smallest.

# The nearest id to s within the source's fuzzy edit distance, or NA. A single
# input form of .fuzzy_suggest_many().
.fuzzy_suggest <- function(source, s, ids) {
  .fuzzy_suggest_many(source, s, ids)
}

# Per-character counts for each string, as an integer matrix with one row per
# string and one column per character of `alphabet`. Characters outside the
# alphabet are not counted.
.char_counts <- function(x, alphabet) {
  chars <- strsplit(x, "")
  code <- match(unlist(chars, use.names = FALSE), alphabet)
  row <- rep.int(seq_along(x), lengths(chars))
  keep <- !is.na(code)
  cells <- row[keep] + (code[keep] - 1L) * length(x)
  matrix(
    tabulate(cells, nbins = length(x) * length(alphabet)),
    nrow = length(x)
  )
}

# The nearest id to each element of s within the source's fuzzy edit distance,
# or NA. The index of the snapshot (lengths, lowercase forms, character counts)
# is built once per call, and each distinct input is searched once.
#
# Only a candidate whose length is within the distance k can match. Among those,
# a candidate whose bag distance (the characters the two strings do not share,
# counted with multiplicity) exceeds k cannot match either, since bag distance
# never exceeds edit distance. utils::adist() then computes the exact unit-cost
# Levenshtein on what is left, the same as the Python side, and radix order
# breaks ties by code point.
#
# When the source sets suggest.case_insensitive, distance is measured between
# lowercase forms so a difference in case costs no edits, matching the
# ignore_case branch of fuzzy_suggest(). The candidates keep their original
# spelling throughout, so the returned suggestion and the code-point tie-break
# are both on the snapshot's own spelling, exactly as in Python.
.fuzzy_suggest_many <- function(source, s, ids) {
  out <- rep(NA_character_, length(s))
  cfg <- source[["suggest"]]$fuzzy
  if (is.null(cfg) || !length(s)) {
    return(out)
  }
  k <- suppressWarnings(as.integer(cfg$max_distance))
  if (length(k) != 1L || is.na(k) || length(ids) == 0L) {
    return(out)
  }
  ignore_case <- isTRUE(source[["suggest"]]$case_insensitive)
  fold <- if (ignore_case) tolower else identity

  uniq <- unique(s)
  probes <- fold(uniq)
  target <- fold(ids)
  id_len <- nchar(ids)
  target_len <- nchar(target)
  alphabet <- unique(unlist(strsplit(probes, ""), use.names = FALSE))
  counts <- .char_counts(target, alphabet)
  probe_counts <- .char_counts(probes, alphabet)

  best <- rep(NA_character_, length(uniq))
  for (j in seq_along(uniq)) {
    cand <- which(abs(id_len - nchar(uniq[j])) <= k)
    if (!length(cand)) {
      next
    }
    shared <- integer(length(cand))
    for (c in which(probe_counts[j, ] > 0L)) {
      shared <- shared + pmin(counts[cand, c], probe_counts[j, c])
    }
    bag <- pmax(nchar(probes[j]), target_len[cand]) - shared
    cand <- cand[bag <= k]
    if (!length(cand)) {
      next
    }
    d <- as.integer(utils::adist(probes[j], target[cand]))
    keep <- !is.na(d) & d <= k
    if (!any(keep)) {
      next
    }
    cand <- cand[keep]
    d <- d[keep]
    best[j] <- sort(ids[cand[d == min(d)]], method = "radix")[1]
  }
  best[match(s, uniq)]
}
