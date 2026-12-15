# Cross-language conformance for remote mode. The default run is backed by the
# recorded fixtures; the live run is opt-in via BIOBOUNCER_REMOTE_TESTS.

.check_remote_corpus <- function(label, live = FALSE) {
  cases <- .corpus_cases(
    system.file("extdata", "corpus", "remote", package = "biobouncer")
  )
  expect_gt(length(cases), 0)
  n_cases <- 0
  for (case in cases) {
    # A simulated failure cannot be reproduced against the live API.
    if (live && isTRUE(case$offline_only)) {
      next
    }
    # A case runs in its own how (remote, or existence with no installed
    # snapshot), with its on_error.
    res <- .assert_case(
      case,
      on_error = if (is.null(case$on_error)) "raise" else case$on_error
    )
    if (!is.null(res)) {
      info <- sprintf("%s %s: %s", case$source_db, label, case$input)
      # An indeterminate case carries an error; no other case does.
      if (isTRUE(case$expect$error)) {
        expect_false(is.na(res$error), info = info)
      } else {
        expect_true(is.na(res$error), info = info)
      }
    }
    n_cases <- n_cases + 1
  }
  expect_gt(n_cases, 0)
}

# Build a fixture-path index once by walking the vendored fixtures tree, keyed by
# (url, id). A GET fixture has no id and is keyed by URL; the URL encodes the
# query. A GraphQL/POST fixture (Open Targets) shares one endpoint URL across ids,
# so it is keyed by its id too, matched from the request body at replay time.
.fixture_key <- function(url, id) {
  if (is.null(id)) url else paste(url, id, sep = "\n")
}

.fixture_index <- local({
  cache <- NULL
  function() {
    if (is.null(cache)) {
      root <- system.file(
        "extdata",
        "fixtures",
        "remote",
        package = "biobouncer"
      )
      paths <- list.files(
        root,
        pattern = "\\.json$",
        recursive = TRUE,
        full.names = TRUE
      )
      idx <- list()
      for (p in paths) {
        fx <- jsonlite::fromJSON(p, simplifyVector = FALSE)
        idx[[.fixture_key(fx$url, fx$id)]] <- p
      }
      cache <<- idx
    }
    cache
  }
})

.fixture_serve <- function(url, id) {
  path <- .fixture_index()[[.fixture_key(url, id)]]
  if (is.null(path)) {
    stop(
      "missing fixture for url: ",
      url,
      " id: ",
      if (is.null(id)) "NA" else id
    )
  }
  fx <- jsonlite::fromJSON(path, simplifyVector = FALSE)
  list(status = fx$status, body = fx$body)
}

# Serve recorded fixtures in place of the live API. A missing fixture fails
# loudly and never reaches the network.
.fixture_transport <- function(url, timeout) {
  .fixture_serve(url, NULL)
}

# GraphQL fixtures are matched by the id carried in the POST body.
.fixture_transport_post <- function(url, body, timeout) {
  id <- jsonlite::fromJSON(body)$variables$ensemblId
  .fixture_serve(url, id)
}

test_that("remote conformance corpus passes against recorded fixtures", {
  withr::local_options(
    biobouncer.remote_transport = .fixture_transport,
    biobouncer.remote_transport_post = .fixture_transport_post
  )
  .check_remote_corpus("remote")
})

test_that("remote conformance corpus passes against the live API", {
  skip_if(Sys.getenv("BIOBOUNCER_REMOTE_TESTS") == "")
  .check_remote_corpus("remote live", live = TRUE)
})
