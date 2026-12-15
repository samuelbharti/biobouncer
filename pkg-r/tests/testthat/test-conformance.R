test_that("shared cross-language test cases pass", {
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
