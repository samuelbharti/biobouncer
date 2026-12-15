test_that(".ensembl_id_prefix extracts the species code", {
  expect_identical(.ensembl_id_prefix("ENSG00000139618"), "")
  expect_identical(.ensembl_id_prefix("ENSMUSG00000059552"), "MUS")
  expect_identical(.ensembl_id_prefix("ENSRNOG00000010756"), "RNO")
  expect_identical(.ensembl_id_prefix("not-an-ensembl-id"), NA_character_)
})

test_that("a human id matches the human species", {
  res <- check_id(
    "ENSG00000139618",
    source_db = "ensembl",
    species = "homo_sapiens"
  )
  expect_true(res$valid)
  expect_identical(res$normalized, "ENSG00000139618")
})

test_that("a mouse id is invalid when human is requested, with no suggestion", {
  res <- check_id(
    "ENSMUSG00000059552",
    source_db = "ensembl",
    species = "homo_sapiens"
  )
  expect_false(res$valid)
  expect_true(is.na(res$normalized))
  expect_true(is.na(res$suggestion))
})

test_that("a taxon id matches the same species by name", {
  res <- check_id("ENSG00000139618", source_db = "ensembl", species = 9606)
  expect_true(res$valid)
  expect_identical(res$normalized, "ENSG00000139618")
})

test_that("an unknown species is an error", {
  expect_error(
    check_id("ENSG00000139618", source_db = "ensembl", species = "platypus"),
    class = "biobouncer_error_unknown_species"
  )
})

test_that("a species check applies to suggestions", {
  matched <- check_id(
    "ensmusg00000059552",
    source_db = "ensembl",
    species = "mus_musculus"
  )
  expect_false(matched$valid)
  expect_identical(matched$suggestion, "ENSMUSG00000059552")

  mismatched <- check_id(
    "ensmusg00000059552",
    source_db = "ensembl",
    species = "homo_sapiens"
  )
  expect_false(mismatched$valid)
  expect_true(is.na(mismatched$suggestion))
})

test_that("a rat id is gated by its encoded species", {
  invalid <- check_id(
    "ENSRNOG00000010756",
    source_db = "ensembl",
    species = "homo_sapiens"
  )
  expect_false(invalid$valid)
  expect_true(is.na(invalid$suggestion))

  suggested <- check_id(
    "ensrnog00000010756",
    source_db = "ensembl",
    species = "rattus_norvegicus"
  )
  expect_false(suggested$valid)
  expect_identical(suggested$suggestion, "ENSRNOG00000010756")
})

test_that("a non-species-aware source ignores species", {
  expect_warning(
    res <- check_id(
      "MONDO:0005148",
      source_db = "mondo",
      species = "homo_sapiens"
    ),
    class = "biobouncer_warning_species_ignored"
  )
  expect_true(res$valid)
  expect_identical(res$normalized, "MONDO:0005148")
  expect_identical(res$species, NA_character_)
})

test_that("pattern mode checks species across a column with missing cells", {
  x <- c("ENSG00000139618", NA, "ENSMUSG00000059552", "ensg00000139618", "x")
  res <- check_id(x, source_db = "ensembl", species = "homo_sapiens")
  expect_identical(res$valid, c(TRUE, NA, FALSE, FALSE, FALSE))
  expect_identical(res$suggestion, c(NA, NA, NA, "ENSG00000139618", NA))
  mouse <- check_id(x, source_db = "ensembl", species = "mus_musculus")
  expect_identical(mouse$valid, c(FALSE, NA, TRUE, FALSE, FALSE))
  # The suggested human id does not match the mouse species, so it is dropped.
  expect_identical(mouse$suggestion, rep(NA_character_, 5))
})
