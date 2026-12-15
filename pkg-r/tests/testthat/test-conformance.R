test_that("cross-language conformance corpus passes", {
  skip_if_not_installed("jsonlite")
  cases <- .corpus_cases(system.file(
    "extdata",
    "corpus",
    package = "biobouncer"
  ))
  expect_gt(length(cases), 0)
  for (case in cases) {
    .assert_case(case)
  }
})
