# suggestion_kind says where a suggestion came from, and repair_id() applies
# every kind except "nearest" unless fuzzy = TRUE.

test_that("suggestion_kind follows the suggestion column", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  res <- check_id(
    c("TP53", "tp53", "MLL", "ERBB1", "TP52", "NOTAGENEZZZ", NA),
    "hgnc",
    how = "cache",
    version = "sample"
  )
  expect_identical(
    res$suggestion,
    c(NA, "TP53", "KMT2A", "EGFR", "TP53", NA, NA)
  )
  expect_identical(
    res$suggestion_kind,
    c(NA, "format", "replaced", "alias", "nearest", NA, NA)
  )
  expect_identical(is.na(res$suggestion_kind), is.na(res$suggestion))
  expect_identical(
    names(res)[4:5],
    c("suggestion", "suggestion_kind")
  )
})

test_that("pattern mode only makes format suggestions", {
  res <- check_id(
    c("mondo:5148", "MONDO_0005148", " MONDO:0005148", "nope"),
    "mondo"
  )
  expect_identical(
    res$suggestion_kind,
    c("format", "format", "format", NA)
  )
})

test_that("a chained suggestion takes the kind of its last step", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  res <- check_id(
    c("go:0006917", "GO:6917", " GO:0006917 "),
    "go",
    how = "cache",
    version = "sample"
  )
  expect_identical(res$suggestion, rep("GO:0006915", 3))
  expect_identical(res$suggestion_kind, rep("replaced", 3))
})

test_that("repair_id leaves a nearest guess alone unless fuzzy is TRUE", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  x <- c("TP53", "tp53", "MLL", "ERBB1", "TP52", "NOTAGENEZZZ", NA)
  expect_identical(
    repair_id(x, "hgnc", how = "cache", version = "sample"),
    c("TP53", "TP53", "KMT2A", "EGFR", "TP52", "NOTAGENEZZZ", NA)
  )
  expect_identical(
    repair_id(x, "hgnc", how = "cache", version = "sample", fuzzy = TRUE),
    c("TP53", "TP53", "KMT2A", "EGFR", "TP53", "NOTAGENEZZZ", NA)
  )
  expect_error(
    repair_id(x, "hgnc", how = "cache", version = "sample", fuzzy = NA)
  )
})

test_that("the report counts a nearest guess as invalid, not repairable", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  rep <- report_id(
    c("TP53", "MLL", "TP52", "NOTAGENEZZZ", NA),
    "hgnc",
    how = "cache",
    version = "sample"
  )
  counts <- summary(rep)
  expect_identical(counts$invalid, 3L)
  expect_identical(counts$repairable, 1L)
  out <- paste(capture.output(print(rep)), collapse = "\n")
  expect_match(out, "1 valid, 1 repairable, 2 invalid, 1 missing of 5")
})

test_that("synthesize_ids carries suggestion_kind", {
  gen <- synthesize_ids("mondo")
  expect_identical(
    is.na(gen$suggestion_kind),
    is.na(gen$suggestion)
  )
  expect_true(all(
    gen$suggestion_kind[gen$category == "repairable"] == "format"
  ))
})

test_that("remote mode chains a format fix into the successor", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      if (grepl("obo_id=GO:0006917", url, fixed = TRUE)) {
        term <- list(
          is_obsolete = TRUE,
          term_replaced_by = "http://purl.obolibrary.org/obo/GO_0006915"
        )
        return(list(
          status = 200,
          body = list(
            page = list(totalElements = 1),
            "_embedded" = list(terms = list(term))
          )
        ))
      }
      list(status = 404, body = NULL)
    }
  )
  res <- check_id(
    c("GO_0006917", " GO:0006917", "GO:0006917"),
    "go",
    how = "remote"
  )
  expect_identical(res$valid, rep(FALSE, 3))
  expect_identical(res$suggestion, rep("GO:0006915", 3))
  expect_identical(res$suggestion_kind, rep("replaced", 3))
})

test_that("a genenames answer that differs only by case is a format fix", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  approved <- function(symbol) {
    list(
      status = 200,
      body = list(
        response = list(
          numFound = 1,
          docs = list(list(symbol = symbol, status = "Approved"))
        )
      )
    )
  }
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      if (endsWith(url, "/brca1")) {
        return(approved("BRCA1"))
      }
      if (endsWith(url, "/FOO")) {
        return(approved("BAR"))
      }
      list(status = 404, body = NULL)
    }
  )
  res <- check_id(c("brca1", "FOO"), "hgnc", how = "remote")
  expect_identical(res$suggestion, c("BRCA1", "BAR"))
  expect_identical(res$suggestion_kind, c("format", "replaced"))
})

test_that(".parse_hgnc_tsv lists the alias keys", {
  tab <- "\t"
  row <- function(...) paste(c(...), collapse = tab)
  lines <- c(
    row("symbol", "status", "prev_symbol", "alias_symbol"),
    row("TP53", "Approved", "", "P53"),
    row("KMT2A", "Approved", "MLL", "MLL1|ALL-1"),
    row("GENEA", "Approved", "OLD1", ""),
    row("GENEB", "Approved", "", "OLD1")
  )
  res <- .parse_hgnc_tsv(lines, .get_source("hgnc")$pattern)
  # OLD1 is a previous symbol of GENEA, so it is replaced, not an alias.
  expect_identical(res$aliases, c("ALL-1", "MLL1", "P53"))
  expect_identical(
    .retired_lines(res$retired, res$aliases),
    c(
      "ALL-1\tKMT2A\talias",
      "MLL\tKMT2A",
      "MLL1\tKMT2A\talias",
      "OLD1\tGENEA",
      "P53\tTP53\talias"
    )
  )
})

test_that("biobouncer_pull writes the alias kind for hgnc", {
  d <- withr::local_tempdir()
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = d)
  tsv <- file.path(withr::local_tempdir(), "hgnc.tsv")
  writeLines(
    c(
      paste("symbol", "status", "prev_symbol", "alias_symbol", sep = "\t"),
      paste("KMT2A", "Approved", "MLL", "HRX", sep = "\t")
    ),
    tsv
  )
  # Point the HGNC download at the local file for the rest of the test.
  old <- .load_sources()[["hgnc"]]$cache$tsv_url
  path <- normalizePath(tsv, winslash = "/")
  .biobouncer_cache$sources[["hgnc"]]$cache$tsv_url <- paste0(
    "file://",
    if (startsWith(path, "/")) "" else "/",
    path
  )
  withr::defer(.biobouncer_cache$sources[["hgnc"]]$cache$tsv_url <- old)
  biobouncer_pull("hgnc", version = "t1", quiet = TRUE)
  expect_identical(
    readLines(file.path(d, "hgnc", "t1.retired.tsv")),
    c("HRX\tKMT2A\talias", "MLL\tKMT2A")
  )
  res <- check_id(c("HRX", "MLL"), "hgnc", how = "cache", version = "t1")
  expect_identical(res$suggestion, c("KMT2A", "KMT2A"))
  expect_identical(res$suggestion_kind, c("alias", "replaced"))
})
