# The species argument: a name, a common name, or a taxon id for a source with a
# species map; an error for anything else; a warning for a source without one.

.mouse <- "ENSMUSG00000059552"
.human <- "ENSG00000139618"

test_that("a species is given by name, common name, or taxon id", {
  for (species in list(
    "mus_musculus",
    "Mus_Musculus",
    "mouse",
    "MOUSE",
    10090,
    10090L,
    "10090"
  )) {
    res <- check_id(.mouse, "ensembl", species = species)
    expect_true(res$valid, info = format(species))
    expect_identical(res$species, "mus_musculus", info = format(species))
    expect_false(check_id(.human, "ensembl", species = species)$valid)
  }
})

test_that("an unknown species is an error that lists what the source accepts", {
  err <- tryCatch(
    check_id(.human, "ensembl", species = "platypus"),
    error = identity
  )
  expect_s3_class(err, "biobouncer_error_unknown_species")
  expect_s3_class(err, "biobouncer_error_invalid_argument")
  msg <- conditionMessage(err)
  expect_match(msg, 'Unknown species "platypus" for "ensembl".', fixed = TRUE)
  flat <- gsub("\\s+", " ", msg)
  expect_match(flat, "homo_sapiens (human, taxon 9606)", fixed = TRUE)
  expect_match(flat, "canis_lupus_familiaris (dog, taxon 9615).", fixed = TRUE)
})

test_that("other species values are errors", {
  for (species in list(
    "platypus",
    12345,
    "",
    "9606.0",
    9606.5,
    TRUE,
    "x9606"
  )) {
    expect_error(
      check_id(.human, "ensembl", species = species),
      class = "biobouncer_error_unknown_species",
      info = format(species)
    )
  }
})

test_that("an unknown species raises before any check", {
  withr::local_options(
    biobouncer.remote_transport = function(url, timeout) {
      stop("an unknown species is refused before any request")
    }
  )
  expect_error(
    check_id(NA, "uniprot", how = "pattern", species = "platypus"),
    class = "biobouncer_error_unknown_species"
  )
  expect_error(
    check_id("P04637", "uniprot", how = "remote", species = "platypus"),
    class = "biobouncer_error_unknown_species"
  )
})

test_that("a versioned id is checked by the species of its base id", {
  expect_true(
    check_id(paste0(.mouse, ".3"), "ensembl", species = "mouse")$valid
  )
  expect_false(
    check_id(paste0(.mouse, ".3"), "ensembl", species = "human")$valid
  )
})

test_that("a source without species warns once per call and drops the species", {
  expect_warning(
    res <- check_id(
      c("MONDO:0005148", "MONDO:0018076"),
      "mondo",
      species = "homo_sapiens"
    ),
    class = "biobouncer_warning_species_ignored"
  )
  expect_identical(res$valid, c(TRUE, TRUE))
  expect_identical(res$species, c(NA_character_, NA_character_))

  warnings <- 0L
  withCallingHandlers(
    check_id(c("MONDO:0005148", "MONDO:0018076"), "mondo", species = "human"),
    biobouncer_warning_species_ignored = function(w) {
      warnings <<- warnings + 1L
      expect_match(conditionMessage(w), "ignored for \"mondo\"", fixed = TRUE)
      invokeRestart("muffleWarning")
    }
  )
  expect_identical(warnings, 1L)
})

test_that("no species gives no warning", {
  expect_no_warning(check_id("MONDO:0005148", "mondo"))
})

test_that("the wrappers and adapters pass the species through", {
  expect_warning(
    is_valid_id("MONDO:0005148", "mondo", species = "human"),
    class = "biobouncer_warning_species_ignored"
  )
  expect_warning(
    report_id("MONDO:0005148", "mondo", species = "human"),
    class = "biobouncer_warning_species_ignored"
  )
  expect_identical(
    id_predicate("ensembl", species = "mouse")(c(.mouse, .human)),
    c(TRUE, FALSE)
  )
})
