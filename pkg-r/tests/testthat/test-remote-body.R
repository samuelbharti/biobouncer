# A 200 reply that does not carry the field that decides a resolver's answer
# (an HTML outage page, a failed GraphQL query, a search reply with no
# count) is indeterminate: it raises, it is never cached, and under on_error =
# "indeterminate" the id is NA with the failure message in its error column.

.unreadable_cases <- list(
  list(
    source = "mondo",
    id = "MONDO:0005148",
    path = c("ols", "mondo"),
    body = NULL
  ),
  list(
    source = "mondo",
    id = "MONDO:0005148",
    path = c("ols", "mondo"),
    body = list(page = list())
  ),
  list(
    source = "hgnc",
    id = "TP53",
    path = c("genenames", "symbol"),
    body = NULL
  ),
  # An approved record with no symbol cannot be compared with the request.
  list(
    source = "hgnc",
    id = "TP53",
    path = c("genenames", "symbol"),
    body = list(
      response = list(numFound = 1, docs = list(list(status = "Approved")))
    )
  ),
  list(
    source = "uniprot",
    id = "P01308",
    path = c("uniprot", "uniprotkb"),
    body = list(organism = list(taxonId = 9606))
  ),
  list(
    source = "refseq",
    id = "NM_000546.6",
    path = c("refseq", "esummary"),
    body = list(header = list(type = "esummary"))
  ),
  list(
    source = "clinvar",
    id = "VCV000012345",
    path = c("clinvar", "esearch"),
    body = list(esearchresult = .json_empty_object())
  ),
  list(
    source = "mirbase",
    id = "MIMAT0000001",
    path = c("mirbase", "rnacentral"),
    body = list(hitCount = "many")
  ),
  list(
    source = "dbsnp",
    id = "rs7412",
    path = c("dbsnp", "refsnp"),
    body = list(refsnp_id = "7412")
  ),
  list(
    source = "opentargets",
    id = "ENSG00000139618",
    path = c("opentargets", "target"),
    body = list(data = NULL, errors = list(list(message = "query failed")))
  )
)

.with_reply <- function(body) {
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      list(status = 200, body = body)
    },
    biobouncer.remote_transport_post = function(url, request, timeout) {
      list(status = 200, body = body)
    },
    .local_envir = parent.frame()
  )
}

test_that("a 200 reply without the field that decides the answer raises", {
  for (case in .unreadable_cases) {
    withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
    .with_reply(case$body)
    expect_error(
      check_id(case$id, source_db = case$source, how = "remote"),
      class = "biobouncer_error_remote",
      info = case$source
    )
    path <- .remote_cache_path(case$path[1], case$path[2], case$id)
    expect_false(file.exists(path), info = case$source)
  }
})

test_that("an unreadable 200 reply is indeterminate under on_error", {
  for (case in .unreadable_cases) {
    withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
    .with_reply(case$body)
    res <- check_id(
      case$id,
      source_db = case$source,
      how = "remote",
      on_error = "indeterminate"
    )
    expect_true(is.na(res$valid), info = case$source)
    expect_match(res$error, "Unreadable remote response", info = case$source)
  }
})

test_that("an Open Targets reply with a null target is still absent", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  .with_reply(list(data = list(target = NULL)))
  res <- check_id("ENSG00000000000", source_db = "opentargets", how = "remote")
  expect_false(res$valid)
  expect_true(is.na(res$error))
})

test_that("a cached entry that no longer answers the question is refetched", {
  withr::local_envvar(BIOBOUNCER_CACHE_DIR = withr::local_tempdir())
  # An entry from an older version: dbSNP once cached a primary record as null.
  path <- .remote_cache_path("dbsnp", "refsnp", "rs7412")
  dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
  writeLines(
    '{"status":200,"body":null,"url":"x","fetched_at":"2026-01-01T00:00:00Z"}',
    path
  )
  calls <- 0L
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      calls <<- calls + 1L
      list(status = 200, body = list(primary_snapshot_data = list(x = 1)))
    }
  )
  res <- check_id("rs7412", source_db = "dbsnp", how = "remote")
  expect_true(res$valid)
  expect_identical(calls, 1L)
  record <- jsonlite::fromJSON(path, simplifyVector = FALSE)
  expect_identical(names(record$body), "primary_snapshot_data")
  # The rewritten entry answers on its own.
  check_id("rs7412", source_db = "dbsnp", how = "remote")
  expect_identical(calls, 1L)
})
