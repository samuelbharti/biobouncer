# The reason code of an invalid result, and the order in which codes win.

# A transport that answers every request with one status and body.
.serve <- function(status, body) {
  function(url, timeout) list(status = status, body = body)
}

# A transport that stands in for a network failure that exhausted its retries.
.unreachable <- function(url, timeout) {
  cli::cli_abort("the service is down", class = "biobouncer_error_remote")
}

test_that("the codes are listed in precedence order", {
  expect_identical(
    .reasons,
    c(
      "wrong_prefix",
      "malformed",
      "species_mismatch",
      "not_current",
      "not_found"
    )
  )
})

test_that("pattern mode reads the prefix of a CURIE of another source", {
  cases <- c(
    "GO:0006915" = "wrong_prefix",
    "NCBITaxon:9606" = "wrong_prefix",
    "hgnc.symbol:TP53" = "wrong_prefix",
    "http://purl.obolibrary.org/obo/GO_0006915" = "wrong_prefix",
    "http://identifiers.org/GO_0006915" = "wrong_prefix",
    " GO:0006915 " = "wrong_prefix",
    "http://example.org/obo/GO_0006915" = "malformed",
    "GO:" = "malformed",
    "1GO:0006915" = "malformed",
    "GO :0006915" = "malformed",
    "GO_0006915" = "malformed",
    "MONDO:abc" = "malformed",
    "mondo:abc" = "malformed",
    " MONDO:0005148" = "malformed",
    "   " = "malformed"
  )
  # An empty value has no name to carry, so it is added last.
  res <- check_id(c(names(cases), ""), "mondo")
  expect_identical(res$valid, rep(FALSE, length(cases) + 1L))
  expect_identical(res$reason, c(unname(cases), "malformed"))
})

test_that("an alt prefix is not a wrong prefix", {
  res <- check_id("Orphanet:abc", "orphanet")
  expect_identical(res$valid, FALSE)
  expect_identical(res$reason, "malformed")
})

test_that("a source with no CURIE prefix never gives wrong_prefix", {
  expect_identical(check_id("GO:0006915", "hgnc")$reason, "malformed")
})

test_that("valid and missing values have no reason", {
  res <- check_id(c("MONDO:0005148", NA, "nope", "MONDO:0005148"), "mondo")
  expect_identical(res$reason, c(NA, NA, "malformed", NA))
})

test_that("the reason column follows suggestion_kind", {
  res <- check_id("MONDO:0005148", "mondo")
  at <- match("suggestion_kind", names(res))
  expect_identical(names(res)[at + 1L], "reason")
})

test_that("a well-formed id of another species is species_mismatch", {
  res <- check_id("ENSMUSG00000059552", "ensembl", species = "human")
  expect_identical(res$reason, "species_mismatch")
})

test_that("malformed comes before species_mismatch", {
  res <- check_id("ensmusg00000059552", "ensembl", species = "human")
  expect_identical(res$suggestion, NA_character_)
  expect_identical(res$reason, "malformed")
})

test_that("cache mode says not_current, malformed, or not_found", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  res <- check_id(
    c("TP53", "tp53", "MLL", "mll", "ERBB1", "TP52", "NOTAGENEZZZ", " TP53"),
    "hgnc",
    how = "cache",
    version = "sample"
  )
  expect_identical(
    res$reason,
    c(
      NA,
      "malformed",
      "not_current",
      "not_current",
      "not_current",
      "not_found",
      "not_found",
      "malformed"
    )
  )
})

test_that("a retired id with no successor is not_current", {
  d <- withr::local_tempdir()
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = d)
  dir.create(file.path(d, "hgnc"))
  writeLines(c("TP53", "TP63"), file.path(d, "hgnc", "t1.txt"))
  writeLines("TP52\t", file.path(d, "hgnc", "t1.retired.tsv"))
  res <- check_id(c("TP52", "TP51"), "hgnc", how = "cache", version = "t1")
  expect_identical(res$suggestion, c(NA, "TP53"))
  expect_identical(res$reason, c("not_current", "not_found"))
})

test_that("cache suggestions carry the reason of the step that matched", {
  src <- .get_source("hgnc")
  ids <- c("TP53", "KMT2A")
  retired <- c(TP54 = "", MLL = "KMT2A")
  out <- .cache_suggestions(
    src,
    c("TP54", "mll", "tp53", "TP52", "ZZZZZZ", "GO:1"),
    c(TRUE, TRUE, TRUE, TRUE, TRUE, FALSE),
    ids,
    retired
  )
  expect_identical(
    out$reason,
    c(
      "not_current",
      "not_current",
      "malformed",
      "not_found",
      "not_found",
      "malformed"
    )
  )
})

test_that("existence mode gives the reason of the mode that answered", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  res <- check_id(
    "MONDO:9999999",
    "mondo",
    how = "existence",
    version = "sample"
  )
  expect_identical(res$how, "cache")
  expect_identical(res$reason, "not_found")
})

test_that("an inactive UniProt entry is not_current and a 404 is not_found", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = .serve(200, list(entryType = "Inactive"))
  )
  res <- check_id("O99999", "uniprot", how = "remote")
  expect_identical(res$valid, FALSE)
  expect_identical(res$reason, "not_current")

  withr::local_options(biobouncer.remote_transport = .serve(404, NULL))
  res <- check_id("O99998", "uniprot", how = "remote")
  expect_identical(res$valid, FALSE)
  expect_identical(res$reason, "not_found")
})

test_that("the remote cache gives the same reason as a fresh response", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(
    biobouncer.remote_transport = .serve(200, list(entryType = "Inactive"))
  )
  first <- check_id("O99999", "uniprot", how = "remote")
  withr::local_options(biobouncer.remote_transport = .unreachable)
  second <- check_id("O99999", "uniprot", how = "remote")
  expect_identical(first$reason, "not_current")
  expect_identical(second$reason, "not_current")
})

test_that("species_mismatch comes before not_current remotely", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  # A secondary accession of a human entry, checked as mouse.
  body <- list(
    primaryAccession = "P04637",
    entryType = "UniProtKB reviewed (Swiss-Prot)",
    organism = list(taxonId = 9606)
  )
  withr::local_options(biobouncer.remote_transport = .serve(200, body))
  res <- check_id("Q15086", "uniprot", how = "remote", species = "mouse")
  expect_identical(res$suggestion, NA_character_)
  expect_identical(res$reason, "species_mismatch")
})

test_that("an absent Ensembl id of another species is species_mismatch", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .serve(400, NULL))
  res <- check_id(
    c("ENSG00000000000", "ENSMUSG00000000000"),
    "ensembl",
    how = "remote",
    species = "mouse"
  )
  expect_identical(res$valid, c(FALSE, FALSE))
  expect_identical(res$reason, c("species_mismatch", "not_found"))
})

test_that("a malformed input stays malformed when its repair cannot be checked", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .unreachable)
  res <- check_id(
    "mondo:5148",
    "mondo",
    how = "remote",
    on_error = "indeterminate"
  )
  expect_identical(res$valid, FALSE)
  expect_identical(res$error, NA_character_)
  expect_identical(res$reason, "malformed")
})

test_that("an indeterminate value has no reason", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  withr::local_options(biobouncer.remote_transport = .unreachable)
  res <- check_id(
    "MONDO:0005148",
    "mondo",
    how = "remote",
    on_error = "indeterminate"
  )
  expect_identical(res$valid, NA)
  expect_false(is.na(res$error))
  expect_identical(res$reason, NA_character_)
})

test_that("the report and synthesize_ids carry the reason", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  rep <- report_id(c("TP53", "MLL"), "hgnc", how = "cache", version = "sample")
  expect_identical(rep$reason, c(NA, "not_current"))
  gen <- synthesize_ids("mondo")
  at <- match("suggestion_kind", names(gen))
  expect_identical(names(gen)[at + 1L], "reason")
  expect_identical(is.na(gen$reason), !(gen$valid %in% FALSE))
})
