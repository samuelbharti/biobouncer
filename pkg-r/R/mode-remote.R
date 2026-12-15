# Remote mode: live existence checks against a source API.
# Mirrors cache mode, with "membership in a snapshot set" replaced by
# "exists via the resolver". Results carry a UTC retrieval timestamp.

# The User-Agent for remote requests and snapshot downloads: the installed
# package version and the repository URL.
.remote_user_agent <- function() {
  paste0(
    "biobouncer/",
    utils::packageVersion("biobouncer"),
    " (+https://github.com/samuelbharti/biobouncer)"
  )
}

# Parse a JSON body, tolerating an empty or non-json payload. A proxy or outage
# can return html instead of json; that is not an error to raise here, since the
# status decides the answer, so an unparseable body becomes NULL.
.remote_parse_body <- function(txt) {
  if (!nzchar(txt)) {
    return(NULL)
  }
  tryCatch(
    jsonlite::fromJSON(txt, simplifyVector = FALSE),
    error = function(e) NULL
  )
}

# Statuses to retry: a rate limit or a server error, usually transient.
.remote_transient_statuses <- c(429L, 500L, 502L, 503L, 504L)
.remote_backoff_base <- 0.5 # seconds, doubling each retry: 0.5, 1.0, ...
.remote_max_attempts <- 3L

# Try fetch() up to `attempts` times, backing off between transient results.
# fetch() returns list(status, body), or NULL for a caught network error. A
# result is transient when it is NULL or its status is in the transient set.
# Between tries it waits base * 2^(try - 1) seconds. Returns the last result,
# which the caller turns into an answer or a raised error.
.remote_retry <- function(
  fetch,
  attempts = .remote_max_attempts,
  base = .remote_backoff_base,
  sleep = Sys.sleep
) {
  resp <- NULL
  for (i in seq_len(attempts)) {
    resp <- fetch()
    if (!is.null(resp) && !(resp$status %in% .remote_transient_statuses)) {
      return(resp)
    }
    if (i < attempts) {
      sleep(base * 2^(i - 1))
    }
  }
  resp
}

# Query parameters that carry a credential, never persisted or logged.
.redacted_params <- c("api_key", "email")

# Mask secret query parameters (the NCBI key, contact email) in a URL. The
# request URL is stored in the remote cache and shown in error messages, and the
# mask keeps a credential in its query string off disk and out of bug reports. A
# URL with no secret parameter is returned unchanged, so offline fixtures and
# cached files stay byte-identical.
.redact_url <- function(url) {
  for (param in .redacted_params) {
    url <- gsub(
      paste0("(?<=[?&]", param, "=)[^&]*"),
      "REDACTED",
      url,
      perl = TRUE
    )
  }
  url
}

# Politeness: the minimum seconds between requests to a host. NCBI allows three
# requests a second without an API key. E-utilities lifts that to ten for a
# request that carries the key; other NCBI services, such as the dbSNP Variation
# API, do not read the key, so they stay at three a second. Other hosts are not
# gated here. Matches _min_interval_for() in the Python package.
.eutils_host <- "eutils.ncbi.nlm.nih.gov"

# The host name of a URL, lower case, or "" when it has none.
.url_host <- function(url) {
  host <- sub(
    "^[A-Za-z][A-Za-z0-9+.-]*://(?:[^/?#@]*@)?([^/?#:]*).*$",
    "\\1",
    url,
    perl = TRUE
  )
  if (identical(host, url)) "" else tolower(host)
}

# Whether the query string of a URL has a non-empty api_key.
.carries_api_key <- function(url) {
  query <- sub("#.*$", "", url)
  grepl("[?&]api_key=[^&]", query, perl = TRUE)
}

# Seconds between requests to host; keyed means the URL carries an api_key.
# Only the NCBI domain and its subdomains are spaced, so a host such as
# "notncbi.nlm.nih.gov" is not.
.min_interval_for <- function(host, keyed = FALSE) {
  if (host == "ncbi.nlm.nih.gov" || endsWith(host, ".ncbi.nlm.nih.gov")) {
    return(if (keyed && host == .eutils_host) 0.1 else 1 / 3)
  }
  0
}

# Seconds since the R session started, a clock that never steps back.
.monotonic <- function() {
  proc.time()[["elapsed"]]
}

# Space out requests to a rate-limited host. Waits, through sleep(), until the
# host's minimum interval has passed since the last request to it, then records
# this request. Returns the seconds waited, invisibly. The concurrent prefetch
# passes a sleep that keeps its transfers running while it waits.
.rate_limit <- function(url, sleep = Sys.sleep) {
  host <- .url_host(url)
  interval <- .min_interval_for(host, .carries_api_key(url))
  if (interval <= 0) {
    return(invisible(0))
  }
  last <- .biobouncer_cache$rate_last[[host]]
  wait <- if (is.null(last)) 0 else interval - (.monotonic() - last)
  if (wait > 0) {
    sleep(wait)
  } else {
    wait <- 0
  }
  if (is.null(.biobouncer_cache$rate_last)) {
    .biobouncer_cache$rate_last <- list()
  }
  .biobouncer_cache$rate_last[[host]] <- .monotonic()
  invisible(wait)
}

# Single GET network seam. A function set in the biobouncer.remote_transport
# option answers in place of the network, which is how the tests run offline.
# The real path spaces NCBI requests (see .rate_limit()) and retries a transient
# failure with exponential backoff before giving up.
.remote_http_get <- function(url, timeout = 30) {
  transport <- getOption("biobouncer.remote_transport", NULL)
  if (is.function(transport)) {
    return(transport(url, timeout))
  }
  .rate_limit(url)
  fetch <- function() {
    handle <- curl::new_handle(
      useragent = .remote_user_agent(),
      timeout = timeout
    )
    curl::handle_setheaders(handle, "Accept" = "application/json")
    tryCatch(
      {
        resp <- curl::curl_fetch_memory(url, handle = handle)
        list(
          status = resp$status_code,
          body = .remote_parse_body(rawToChar(resp$content))
        )
      },
      error = function(e) NULL
    )
  }
  resp <- .remote_retry(fetch)
  if (is.null(resp)) {
    cli::cli_abort(
      c(
        "Remote request failed for {.url {.redact_url(url)}}.",
        i = "The request did not complete after retrying."
      ),
      class = "biobouncer_error_remote"
    )
  }
  resp
}

# POST network seam for GraphQL resolvers (Open Targets), where the query travels
# in the body. A function set in the biobouncer.remote_transport_post option
# answers in place of the network. Mirrors .remote_http_get, spacing NCBI
# requests and retrying a transient failure before giving up.
.remote_http_post <- function(url, body, timeout = 30) {
  transport <- getOption("biobouncer.remote_transport_post", NULL)
  if (is.function(transport)) {
    return(transport(url, body, timeout))
  }
  .rate_limit(url)
  fetch <- function() {
    handle <- curl::new_handle(
      useragent = .remote_user_agent(),
      timeout = timeout
    )
    curl::handle_setheaders(
      handle,
      "Accept" = "application/json",
      "Content-Type" = "application/json"
    )
    curl::handle_setopt(handle, post = TRUE, postfields = body)
    tryCatch(
      {
        resp <- curl::curl_fetch_memory(url, handle = handle)
        list(
          status = resp$status_code,
          body = .remote_parse_body(rawToChar(resp$content))
        )
      },
      error = function(e) NULL
    )
  }
  resp <- .remote_retry(fetch)
  if (is.null(resp)) {
    cli::cli_abort(
      c(
        "Remote request failed for {.url {.redact_url(url)}}.",
        i = "The request did not complete after retrying."
      ),
      class = "biobouncer_error_remote"
    )
  }
  resp
}

# Turn an identifier into a safe file name: every character outside
# [A-Za-z0-9._-] becomes "_". Keeps an id with a colon, a slash, or a ">" (such
# as an HGVS variant) usable as a cache or fixture file name. Matches the rule
# in _remote.py.
.safe_ident <- function(id) {
  gsub("[^A-Za-z0-9._-]", "_", id)
}

# Cache path for a resolved id, keyed by resolver and its subdirectory. The file
# name is the safe form of the id plus the first 12 hex characters of the SHA-256
# of the exact id (UTF-8), so two ids that share a safe form (c.100+5del and
# c.100_5del) or differ only by case (tp53 and TP53, on a case-insensitive file
# system) never share a cache file. Matches _remote_cache_path() in Python.
.remote_cache_path <- function(resolver, subkey, id) {
  hash <- substr(cli::hash_sha256(enc2utf8(id)), 1L, 12L)
  file.path(
    biobouncer_cache_dir(),
    "remote",
    resolver,
    subkey,
    paste0(.safe_ident(id), "-", hash, ".json")
  )
}

# The current UTC time as a second-precision ISO-8601 stamp.
.utc_stamp <- function() {
  format(Sys.time(), "%Y-%m-%dT%H:%M:%SZ", tz = "UTC")
}

# Cache time-to-live in seconds from BIOBOUNCER_REMOTE_TTL, or NULL. Unset or
# zero means no expiry: a cached response is served regardless of age. A
# positive value makes a cached response older than that many seconds stale, so
# it is refetched. A value that is not a non-negative number of seconds (such as
# "1h" or "-5") warns once per session and then also means no expiry.
.remote_ttl <- function() {
  raw <- Sys.getenv("BIOBOUNCER_REMOTE_TTL", unset = "")
  if (!nzchar(raw)) {
    return(NULL)
  }
  ttl <- suppressWarnings(as.numeric(raw))
  if (is.na(ttl) || ttl < 0) {
    .warn_bad_ttl(raw)
    return(NULL)
  }
  if (ttl == 0) {
    return(NULL)
  }
  ttl
}

# Warn about an unusable BIOBOUNCER_REMOTE_TTL value, once per session.
.warn_bad_ttl <- function(raw) {
  if (isTRUE(.biobouncer_cache$ttl_warned)) {
    return(invisible())
  }
  .biobouncer_cache$ttl_warned <- TRUE
  cli::cli_warn(
    c(
      "Ignoring {.envvar BIOBOUNCER_REMOTE_TTL} value {.val {raw}}.",
      i = "Set it to a number of seconds, such as {.val 3600}.",
      i = "Until then, cached remote responses do not expire."
    ),
    class = "biobouncer_warning_ttl"
  )
}

# Concurrent remote lookups, from BIOBOUNCER_REMOTE_WORKERS (default 1). One means
# sequential, which keeps the offline suite and the shared test cases
# deterministic. A larger value checks a big column faster on the live path.
.remote_workers <- function() {
  raw <- Sys.getenv("BIOBOUNCER_REMOTE_WORKERS", unset = "")
  if (!nzchar(raw)) {
    return(1L)
  }
  n <- suppressWarnings(as.integer(raw))
  if (is.na(n) || n < 1L) 1L else n
}

# Whether a response fetched at fetched_at has aged past ttl seconds. A missing
# or unparseable timestamp is treated as stale so it is refetched.
.is_stale <- function(fetched_at, ttl) {
  if (is.null(ttl)) {
    return(FALSE)
  }
  if (is.null(fetched_at) || is.na(fetched_at) || !nzchar(fetched_at)) {
    return(TRUE)
  }
  stamped <- as.POSIXct(fetched_at, format = "%Y-%m-%dT%H:%M:%SZ", tz = "UTC")
  if (is.na(stamped)) {
    return(TRUE)
  }
  as.numeric(difftime(Sys.time(), stamped, units = "secs")) > ttl
}

# Whether a parsed JSON value is an object. jsonlite reads an object as a named
# list (an empty object as a named empty list), an array as an unnamed list, and
# a scalar as an atomic vector.
.is_json_object <- function(x) {
  is.list(x) && !is.null(names(x))
}

# A count field read as one number: a JSON number or a string of digits. NA when
# the field is missing or does not read as a number.
.json_count <- function(x) {
  if (length(x) != 1L || !(is.numeric(x) || is.character(x))) {
    return(NA_real_)
  }
  n <- suppressWarnings(as.numeric(x))
  if (is.na(n)) NA_real_ else n
}

# Raise for a 200 response whose body does not carry the field that decides the
# answer, such as an HTML outage page served with a 200. Like an unexpected
# status, it cannot decide existence, so it is never cached.
.remote_abort_body <- function(field) {
  cli::cli_abort(
    c(
      "Unreadable remote response: the 200 reply has no {.field {field}}.",
      i = "Existence could not be determined."
    ),
    class = "biobouncer_error_remote"
  )
}

# The OLS totalElements count as a number, or NA when the body does not carry it.
.ols_total <- function(body) {
  page <- if (.is_json_object(body)) body[["page"]] else NULL
  total <- if (.is_json_object(page)) page[["totalElements"]] else NULL
  if (is.numeric(total) && length(total) == 1L && !is.na(total)) {
    total
  } else {
    NA_real_
  }
}

# Matching-term count in an OLS response, 0 when absent or malformed.
.ols_count <- function(body) {
  total <- tryCatch(
    as.integer(body$page$totalElements),
    error = function(e) NA_integer_
  )
  if (length(total) == 0L || is.na(total)) {
    0L
  } else {
    total
  }
}

# Normalize an OBO reference to a colon obo_id. Accepts a short form such as
# "GO_0006915", a full IRI such as ".../MONDO_0005016", or NULL/empty. Takes the
# substring after the last slash, then turns the first underscore into a colon.
# Returns NULL for a NULL or empty input.
.normalize_obo <- function(s) {
  if (is.null(s) || length(s) != 1L || !nzchar(s)) {
    return(NULL)
  }
  tail <- sub(".*/", "", s)
  sub("_", ":", tail)
}

# Whether a UniProtKB entry is active. A retired accession returns 200 with an
# "Inactive" entryType, which is not valid. A 200 body with no entryType string
# does not answer the question, so it raises.
.uniprot_active <- function(body) {
  entry <- if (.is_json_object(body)) body[["entryType"]] else NULL
  if (!is.character(entry) || length(entry) != 1L || is.na(entry)) {
    .remote_abort_body("entryType")
  }
  startsWith(entry, "UniProtKB")
}

# Whether UniProt answered with an inactive (deleted) entry. Called only for an
# id exists() reported absent. A 200 answer is then an entry UniProt knows that
# is no longer active; a 404 is an unknown accession.
.uniprot_inactive <- function(status, body) {
  status == 200
}

# A UniProt secondary accession resolves to the entry of its primary accession,
# so an active entry whose primaryAccession differs from the requested id is not
# current; the primary accession is the suggestion. A body with no
# primaryAccession is treated as current.
.uniprot_retired <- function(source, id, body) {
  primary <- if (.is_json_object(body)) body[["primaryAccession"]] else NULL
  if (
    is.character(primary) &&
      length(primary) == 1L &&
      !is.na(primary) &&
      nzchar(primary) &&
      !identical(primary, id)
  ) {
    return(list(retired = TRUE, successor = primary))
  }
  list(retired = FALSE, successor = NULL)
}

# Raise for a status that cannot decide existence. Fetches never cache such a
# response, so a later run retries it.
.remote_abort_status <- function(status) {
  cli::cli_abort(
    c(
      "Unexpected remote status {.val {status}}.",
      i = "Existence could not be determined."
    ),
    class = "biobouncer_error_remote"
  )
}

# Whether a UniProt entry's organism matches the requested species. species is
# a canonical name from the source's species map (see .resolve_species()). No
# species, a source without the organism scheme, or a body with no organism
# taxon id all pass. Otherwise the entry's organism taxon id has to equal the
# taxon of the requested species.
.uniprot_species_ok <- function(source, body, species) {
  entry <- .species_entry(source, species)
  if (is.null(entry)) {
    return(TRUE)
  }
  if (!identical(source[["species"]]$scheme, "uniprot_organism")) {
    return(TRUE)
  }
  taxon <- entry$taxon
  if (is.null(taxon) || is.null(body$organism$taxonId)) {
    return(TRUE)
  }
  isTRUE(as.integer(body$organism$taxonId) == as.integer(taxon))
}

# The primary rsID number a merged RefSNP record points to, or NULL for a
# primary record.
.dbsnp_merged_into <- function(body) {
  merged <- if (.is_json_object(body)) body[["merged_snapshot_data"]] else NULL
  merged <- if (.is_json_object(merged)) merged[["merged_into"]] else NULL
  if (is.null(merged) || length(merged) == 0L) {
    return(NULL)
  }
  as.character(merged[[1]])
}

# The RefSNP record blocks a dbSNP 200 body can carry. A body has to carry at
# least one of them to answer the question.
.dbsnp_blocks <- c(
  "primary_snapshot_data",
  "merged_snapshot_data",
  "withdrawn_snapshot_data"
)

# The blocks present in a dbSNP body, in .dbsnp_blocks order.
.dbsnp_present <- function(body) {
  if (!.is_json_object(body)) {
    return(character(0))
  }
  .dbsnp_blocks[.dbsnp_blocks %in% names(body)]
}

# An empty JSON object, which jsonlite writes as {}.
.json_empty_object <- function() {
  structure(list(), names = character(0))
}

# Shared building blocks for existence-only resolvers whose whole answer is the
# HTTP status: 200 exists, 404 is absent, the body is never consulted, and the id
# is neither species scoped nor tracked for retirement.
.exists_by_404 <- function(status, body) {
  if (status == 200) {
    return(TRUE)
  }
  if (status == 404) {
    return(FALSE)
  }
  .remote_abort_status(status)
}
.no_cache_body <- function(status, body) NULL
.species_agnostic <- function(source, id, body, species) TRUE
.never_retired <- function(source, id, body) {
  list(retired = FALSE, successor = NULL)
}

# Extra E-utilities query params when an NCBI key is configured, else "". NCBI
# throttles anonymous E-utilities at three requests a second and lifts it to ten
# with a key. When NCBI_API_KEY is set the key is added, along with the tool and
# (when NCBI_EMAIL is set) email that NCBI asks callers to identify with. With no
# key the URL is unchanged, so the offline fixtures stay valid.
.ncbi_suffix <- function() {
  key <- Sys.getenv("NCBI_API_KEY", unset = "")
  if (!nzchar(key)) {
    return("")
  }
  parts <- c(
    paste0("api_key=", utils::URLencode(key, reserved = TRUE)),
    "tool=biobouncer"
  )
  email <- Sys.getenv("NCBI_EMAIL", unset = "")
  if (nzchar(email)) {
    parts <- c(
      parts,
      paste0("email=", utils::URLencode(email, reserved = TRUE))
    )
  }
  paste0("&", paste(parts, collapse = "&"))
}

# RefSeq accessions split across two NCBI databases by their molecule prefix.
# Protein accessions live in the protein database; the rest are nucleotide
# records in nuccore.
.refseq_protein_prefixes <- c("AP", "NP", "WP", "XP", "YP", "ZP")
.refseq_db <- function(id) {
  prefix <- toupper(sub("_.*$", "", id))
  if (prefix %in% .refseq_protein_prefixes) "protein" else "nuccore"
}
# Whether an E-utilities esummary response resolved the accession to a uid. A
# body with no result object raises.
.esummary_has_uid <- function(body) {
  result <- if (.is_json_object(body)) body[["result"]] else NULL
  if (!.is_json_object(result)) {
    .remote_abort_body("result")
  }
  length(result[["uids"]]) >= 1L
}
# The hit count from an E-utilities esearch response (it is a string), or NA
# when the body does not carry one.
.esearch_count <- function(body) {
  result <- if (.is_json_object(body)) body[["esearchresult"]] else NULL
  if (!.is_json_object(result)) {
    return(NA_real_)
  }
  .json_count(result[["count"]])
}

# The hit count from an EBI Search response, or NA when the body does not carry
# one.
.ebisearch_hitcount <- function(body) {
  if (!.is_json_object(body)) {
    return(NA_real_)
  }
  .json_count(body[["hitCount"]])
}

# A fixed, minimal Open Targets query: fetch the target by its Ensembl gene id.
.opentargets_query <- paste(
  "query biobouncer($ensemblId: String!)",
  "{ target(ensemblId: $ensemblId) { id } }"
)

# The target node from an Open Targets GraphQL response, or NULL.
.opentargets_target <- function(body) {
  data <- if (.is_json_object(body)) body[["data"]] else NULL
  if (.is_json_object(data)) data[["target"]] else NULL
}

# Whether an Open Targets GraphQL reply answers the question: data is an object
# and there is no non-empty errors list. A null data with errors is a failed
# query, not an absent target.
.opentargets_readable <- function(body) {
  .is_json_object(body) &&
    .is_json_object(body[["data"]]) &&
    length(body[["errors"]]) == 0L
}

# The first doc of a genenames fetch when it is an approved record, or NULL. A
# body with no numeric response.numFound raises, as does an approved doc with no
# symbol, since neither answers the question.
.genenames_doc <- function(body) {
  resp <- if (.is_json_object(body)) body[["response"]] else NULL
  found <- if (.is_json_object(resp)) {
    .json_count(resp[["numFound"]])
  } else {
    NA_real_
  }
  if (is.na(found)) {
    .remote_abort_body("response.numFound")
  }
  if (found < 1) {
    return(NULL)
  }
  docs <- resp[["docs"]]
  if (!is.list(docs) || length(docs) == 0L) {
    return(NULL)
  }
  doc <- docs[[1]]
  if (!.is_json_object(doc) || !identical(doc[["status"]], "Approved")) {
    return(NULL)
  }
  symbol <- doc[["symbol"]]
  if (
    !is.character(symbol) ||
      length(symbol) != 1L ||
      is.na(symbol) ||
      !nzchar(symbol)
  ) {
    .remote_abort_body("response.docs.symbol")
  }
  doc
}

# The Mutalyzer error code for a reference sequence it could not retrieve.
.mutalyzer_retrieval <- "ERETR"

# The code of each error in a Mutalyzer 422 body (custom.errors), as a
# character vector.
.mutalyzer_error_codes <- function(body) {
  custom <- if (.is_json_object(body)) body[["custom"]] else NULL
  errors <- if (.is_json_object(custom)) custom[["errors"]] else NULL
  if (!is.list(errors)) {
    return(character(0))
  }
  codes <- lapply(errors, function(e) {
    code <- if (.is_json_object(e)) e[["code"]] else NULL
    if (is.character(code) && length(code) == 1L) code else NULL
  })
  as.character(unlist(codes))
}

# Whether a genenames fetch resolved to an approved symbol.
.genenames_approved <- function(body) {
  !is.null(.genenames_doc(body))
}

# genenames matches a symbol without case, so a fetch of "brca1" returns the
# approved record for "BRCA1". When the approved spelling differs from the
# requested id, the id is not valid and the approved symbol is the suggestion,
# as in cache mode.
.genenames_retired <- function(source, id, body) {
  symbol <- .genenames_doc(body)[["symbol"]]
  if (!is.null(symbol) && !identical(symbol, id)) {
    return(list(retired = TRUE, successor = symbol))
  }
  list(retired = FALSE, successor = NULL)
}

# Resolver definitions. Each maps a source and id to a URL, decides existence
# from a status and body, and names the minimal body to persist. A resolver is
# selected by source$remote$resolver and names its cache and fixture subtree.
# An optional successor_kind(id, successor) names the suggestion kind of a
# successor; without it the kind is "replaced". An optional inactive(status,
# body) decides, for an id exists() reported absent, whether the source still
# knows it as an inactive record (reason "not_current") and not as an unknown
# id (reason "not_found"); without it the id is unknown.
.remote_resolvers <- list(
  ols = list(
    name = "ols",
    subkey = function(source) source$remote$ols_ontology,
    url = function(source, id) {
      # A source may set obo_prefix to rewrite the id's prefix for OLS, for
      # example ORPHA:558 becomes Orphanet:558 for the ordo ontology.
      obo <- if (!is.null(source$remote$obo_prefix)) {
        paste0(source$remote$obo_prefix, ":", sub("^[^:]*:", "", id))
      } else {
        id
      }
      sprintf(
        "https://www.ebi.ac.uk/ols4/api/ontologies/%s/terms?obo_id=%s",
        source$remote$ols_ontology,
        obo
      )
    },
    exists = function(status, body) {
      if (status == 200) {
        total <- .ols_total(body)
        if (is.na(total)) {
          .remote_abort_body("page.totalElements")
        }
        return(total >= 1)
      }
      if (status == 404) {
        return(FALSE)
      }
      .remote_abort_status(status)
    },
    cache_body = function(status, body) {
      if (status == 200) {
        term <- tryCatch(
          body$"_embedded"$terms[[1]],
          error = function(e) NULL
        )
        list(
          page = list(totalElements = .ols_count(body)),
          "_embedded" = list(
            terms = list(list(
              is_obsolete = isTRUE(term$is_obsolete),
              term_replaced_by = term$term_replaced_by
            ))
          )
        )
      } else {
        NULL
      }
    },
    species_ok = function(source, id, body, species) TRUE,
    retired = function(source, id, body) {
      term <- tryCatch(
        body$"_embedded"$terms[[1]],
        error = function(e) NULL
      )
      if (isTRUE(term$is_obsolete)) {
        list(
          retired = TRUE,
          successor = .normalize_obo(term$term_replaced_by)
        )
      } else {
        list(retired = FALSE, successor = NULL)
      }
    }
  ),
  ensembl = list(
    name = "ensembl",
    subkey = function(source) "id",
    url = function(source, id) {
      sprintf(
        "https://rest.ensembl.org/lookup/id/%s?content-type=application/json",
        id
      )
    },
    # Ensembl answers 400 for a well-formed but unknown id; a 404 is treated as
    # absent too.
    exists = function(status, body) {
      if (status == 200) {
        return(TRUE)
      }
      if (status == 400 || status == 404) {
        return(FALSE)
      }
      .remote_abort_status(status)
    },
    cache_body = function(status, body) NULL,
    species_ok = function(source, id, body, species) {
      .species_ok(source, id, species)
    },
    retired = .never_retired
  ),
  uniprot = list(
    name = "uniprot",
    subkey = function(source) "uniprotkb",
    url = function(source, id) {
      sprintf("https://rest.uniprot.org/uniprotkb/%s.json", id)
    },
    exists = function(status, body) {
      if (status == 200) {
        return(.uniprot_active(body))
      }
      if (status == 404) {
        return(FALSE)
      }
      .remote_abort_status(status)
    },
    # Persist the fields that decide the answer: the entry type, the primary
    # accession (for a secondary accession), and the organism taxon.
    cache_body = function(status, body) {
      if (status == 200) {
        taxon <- tryCatch(body$organism$taxonId, error = function(e) NULL)
        list(
          primaryAccession = body[["primaryAccession"]],
          entryType = body[["entryType"]],
          organism = list(taxonId = taxon)
        )
      } else {
        NULL
      }
    },
    species_ok = function(source, id, body, species) {
      .uniprot_species_ok(source, body, species)
    },
    retired = .uniprot_retired,
    inactive = .uniprot_inactive
  ),
  mutalyzer = list(
    name = "mutalyzer",
    subkey = function(source) "normalize",
    url = function(source, id) {
      paste0(
        "https://mutalyzer.nl/api/normalize/",
        utils::URLencode(id, reserved = TRUE)
      )
    },
    # Mutalyzer normalizes a valid variant (200) and rejects one that is not
    # consistent with its reference (422): a wrong reference base or residue, or
    # a coordinate out of range. A 422 whose errors include ERETR means the
    # reference could not be retrieved, which says nothing about the variant,
    # so it raises and the variant is indeterminate.
    exists = function(status, body) {
      if (status == 200) {
        return(TRUE)
      }
      if (status == 422) {
        if (.mutalyzer_retrieval %in% .mutalyzer_error_codes(body)) {
          cli::cli_abort(
            c(
              "Mutalyzer could not retrieve the reference sequence (ERETR).",
              i = "Existence could not be determined."
            ),
            class = "biobouncer_error_remote"
          )
        }
        return(FALSE)
      }
      .remote_abort_status(status)
    },
    # The status carries the whole answer, so no body is persisted.
    cache_body = function(status, body) NULL,
    # An HGVS variant is named against a specific reference, not a species map.
    species_ok = function(source, id, body, species) TRUE,
    retired = .never_retired
  ),
  dbsnp = list(
    name = "dbsnp",
    subkey = function(source) "refsnp",
    url = function(source, id) {
      number <- if (startsWith(tolower(id), "rs")) substring(id, 3) else id
      paste0("https://api.ncbi.nlm.nih.gov/variation/v0/refsnp/", number)
    },
    # A 200 body has to carry a primary, merged, or withdrawn record block.
    exists = function(status, body) {
      if (status == 200) {
        if (!length(.dbsnp_present(body))) {
          .remote_abort_body(paste(.dbsnp_blocks, collapse = " or "))
        }
        return(TRUE)
      }
      if (status == 404) {
        return(FALSE)
      }
      .remote_abort_status(status)
    },
    # Persist only a marker of the record block the body had: the merge pointer
    # for a merged record, else an empty withdrawn or primary block.
    cache_body = function(status, body) {
      if (status != 200) {
        return(NULL)
      }
      target <- .dbsnp_merged_into(body)
      if (!is.null(target)) {
        return(list(
          merged_snapshot_data = list(merged_into = list(target))
        ))
      }
      present <- .dbsnp_present(body)
      block <- if ("withdrawn_snapshot_data" %in% present) {
        "withdrawn_snapshot_data"
      } else {
        present[1]
      }
      out <- list(.json_empty_object())
      names(out) <- block
      out
    },
    species_ok = function(source, id, body, species) TRUE,
    # A merged rsID still resolves but is not current; suggest the primary id.
    # A withdrawn rsID also resolves but is not current, and has no successor.
    retired = function(source, id, body) {
      target <- .dbsnp_merged_into(body)
      if (!is.null(target)) {
        return(list(retired = TRUE, successor = paste0("rs", target)))
      }
      if ("withdrawn_snapshot_data" %in% .dbsnp_present(body)) {
        return(list(retired = TRUE, successor = NULL))
      }
      list(retired = FALSE, successor = NULL)
    }
  ),
  pdb = list(
    name = "pdb",
    subkey = function(source) "entry",
    url = function(source, id) {
      paste0("https://data.rcsb.org/rest/v1/core/entry/", id)
    },
    exists = .exists_by_404,
    cache_body = .no_cache_body,
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  chembl = list(
    name = "chembl",
    subkey = function(source) "lookup",
    # The id-lookup endpoint resolves a ChEMBL id of any entity type (compound,
    # target, assay, document, and so on), so one call covers the whole source.
    url = function(source, id) {
      paste0(
        "https://www.ebi.ac.uk/chembl/api/data/chembl_id_lookup/",
        id,
        ".json"
      )
    },
    exists = .exists_by_404,
    cache_body = .no_cache_body,
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  reactome = list(
    name = "reactome",
    subkey = function(source) "query",
    url = function(source, id) {
      paste0("https://reactome.org/ContentService/data/query/", id)
    },
    exists = .exists_by_404,
    cache_body = .no_cache_body,
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  interpro = list(
    name = "interpro",
    subkey = function(source) source$remote$interpro_db,
    # One InterPro API serves several member databases; the source names which
    # (interpro or pfam), and the entry path selects it.
    url = function(source, id) {
      paste0(
        "https://www.ebi.ac.uk/interpro/api/entry/",
        source$remote$interpro_db,
        "/",
        id
      )
    },
    # The entry endpoint answers 204 (no content) for a well-formed accession
    # that is not a current entry, and 200 when it exists.
    exists = function(status, body) {
      if (status == 200) {
        return(TRUE)
      }
      if (status == 204 || status == 404) {
        return(FALSE)
      }
      .remote_abort_status(status)
    },
    # The status carries the whole answer, so no body is persisted.
    cache_body = function(status, body) NULL,
    # A family or domain accession is not species scoped.
    species_ok = function(source, id, body, species) TRUE,
    # Existence only; a deleted accession is reported as absent, not with a
    # successor.
    retired = .never_retired
  ),
  rfam = list(
    name = "rfam",
    subkey = function(source) "family",
    url = function(source, id) {
      paste0("https://rfam.org/family/", id, "?content-type=application/json")
    },
    exists = .exists_by_404,
    cache_body = .no_cache_body,
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  uniparc = list(
    name = "uniparc",
    subkey = function(source) "uniparc",
    url = function(source, id) {
      paste0("https://rest.uniprot.org/uniparc/", id, ".json")
    },
    exists = .exists_by_404,
    cache_body = .no_cache_body,
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  complexportal = list(
    name = "complexportal",
    subkey = function(source) "complex",
    url = function(source, id) {
      paste0("https://www.ebi.ac.uk/intact/complex-ws/complex/", id)
    },
    exists = .exists_by_404,
    cache_body = .no_cache_body,
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  wikipathways = list(
    name = "wikipathways",
    subkey = function(source) "pathways",
    # The asset path repeats the id: .../pathways/WP554/WP554.gpml.
    url = function(source, id) {
      paste0(
        "https://www.wikipathways.org/wikipathways-assets/pathways/",
        id,
        "/",
        id,
        ".gpml"
      )
    },
    exists = .exists_by_404,
    cache_body = .no_cache_body,
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  prosite = list(
    name = "prosite",
    subkey = function(source) "entry",
    # One ExPASy entry endpoint resolves both PROSITE patterns and profiles.
    url = function(source, id) {
      paste0("https://prosite.expasy.org/", id)
    },
    exists = .exists_by_404,
    cache_body = .no_cache_body,
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  refseq = list(
    name = "refseq",
    subkey = function(source) "esummary",
    url = function(source, id) {
      paste0(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=",
        .refseq_db(id),
        "&id=",
        id,
        "&retmode=json",
        .ncbi_suffix()
      )
    },
    # esummary answers 200 with an empty uid list and an error field for an
    # unknown accession, so existence is decided from the body, not the status.
    exists = function(status, body) {
      if (status != 200) {
        .remote_abort_status(status)
      }
      .esummary_has_uid(body)
    },
    # Persist only the resolved uid list, which is all existence needs.
    cache_body = function(status, body) {
      if (status == 200) {
        uids <- body[["result"]][["uids"]]
        if (is.null(uids)) {
          uids <- list()
        }
        list(result = list(uids = as.list(uids)))
      } else {
        NULL
      }
    },
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  clinvar = list(
    name = "clinvar",
    subkey = function(source) "esearch",
    # esearch matches a full accession of any type (VCV, RCV, or SCV), so one
    # search covers the whole source.
    url = function(source, id) {
      paste0(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        "?db=clinvar&term=",
        id,
        "&retmode=json",
        .ncbi_suffix()
      )
    },
    # A 200 body has to carry esearchresult.count.
    exists = function(status, body) {
      if (status != 200) {
        .remote_abort_status(status)
      }
      count <- .esearch_count(body)
      if (is.na(count)) {
        .remote_abort_body("esearchresult.count")
      }
      count >= 1
    },
    # Persist only the hit count, which is all existence needs.
    cache_body = function(status, body) {
      if (status == 200) {
        list(esearchresult = list(count = as.character(.esearch_count(body))))
      } else {
        NULL
      }
    },
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  mirbase = list(
    name = "mirbase",
    subkey = function(source) "rnacentral",
    # miRBase has no existence API, so a mature accession is checked against
    # RNAcentral through EBI Search, which indexes miRBase.
    url = function(source, id) {
      paste0(
        "https://www.ebi.ac.uk/ebisearch/ws/rest/rnacentral?query=",
        id,
        "&format=json"
      )
    },
    # A 200 body has to carry hitCount.
    exists = function(status, body) {
      if (status != 200) {
        .remote_abort_status(status)
      }
      count <- .ebisearch_hitcount(body)
      if (is.na(count)) {
        .remote_abort_body("hitCount")
      }
      count >= 1
    },
    # Persist only the hit count, which is all existence needs.
    cache_body = function(status, body) {
      if (status == 200) {
        list(hitCount = .ebisearch_hitcount(body))
      } else {
        NULL
      }
    },
    species_ok = .species_agnostic,
    retired = .never_retired
  ),
  genenames = list(
    name = "genenames",
    subkey = function(source) "symbol",
    # The HGNC REST service answers JSON only through the Accept header, which the
    # transport sends for every request. A previous or withdrawn symbol is not an
    # approved symbol and so is absent here; cache mode carries the successor map.
    url = function(source, id) {
      paste0("https://rest.genenames.org/fetch/symbol/", id)
    },
    exists = function(status, body) {
      if (status == 200) {
        return(.genenames_approved(body))
      }
      if (status == 404) {
        return(FALSE)
      }
      .remote_abort_status(status)
    },
    # Persist only the count and the first doc's symbol and status, which is
    # all the answer needs.
    cache_body = function(status, body) {
      if (status == 200) {
        resp <- body[["response"]]
        docs <- resp[["docs"]]
        kept <- if (length(docs) && .is_json_object(docs[[1]])) {
          list(list(
            symbol = docs[[1]][["symbol"]],
            status = docs[[1]][["status"]]
          ))
        } else {
          list()
        }
        list(response = list(numFound = resp[["numFound"]], docs = kept))
      } else {
        NULL
      }
    },
    species_ok = .species_agnostic,
    retired = .genenames_retired,
    # genenames answers a symbol in another case with the approved spelling, so
    # a successor that differs only by case is a format fix.
    successor_kind = function(id, successor) {
      if (tolower(successor) == tolower(id)) "format" else "replaced"
    }
  ),
  opentargets = list(
    name = "opentargets",
    subkey = function(source) "target",
    # The Open Targets Platform API is GraphQL: one endpoint for every id, with
    # the query and id in the POST body that .remote_http_post sends.
    url = function(source, id) {
      "https://api.platform.opentargets.org/api/v4/graphql"
    },
    body = function(source, id) {
      jsonlite::toJSON(
        list(query = .opentargets_query, variables = list(ensemblId = id)),
        auto_unbox = TRUE
      )
    },
    exists = function(status, body) {
      # 200 with a null target means a gene the platform does not cover. A reply
      # with no data object, or with errors, does not answer the question.
      if (status == 200) {
        if (!.opentargets_readable(body)) {
          .remote_abort_body("data")
        }
        return(!is.null(.opentargets_target(body)))
      }
      .remote_abort_status(status)
    },
    cache_body = function(status, body) {
      if (status == 200) {
        target <- .opentargets_target(body)
        keep <- if (!is.null(target)) list(id = target$id) else NULL
        list(data = list(target = keep))
      } else {
        NULL
      }
    },
    species_ok = .species_agnostic,
    retired = .never_retired
  )
)

.get_resolver <- function(source) {
  remote <- source$remote
  if (
    is.null(remote) ||
      is.null(remote$resolver) ||
      !remote$resolver %in% names(.remote_resolvers)
  ) {
    cli::cli_abort(
      c(
        "No remote resolver for {.val {source$key}}.",
        i = "Remote mode needs a source with a supported resolver."
      ),
      class = "biobouncer_error_no_resolver"
    )
  }
  .remote_resolvers[[remote$resolver]]
}

# A usable cached response for an id: list(status, body, fetched_at, exists), or
# NULL when there is no cache file, the file is corrupt or has no status, it is
# older than ttl seconds, or its existence check raises. The last case is an
# entry written by an older package version without a field that check reads;
# like a corrupt file, it is ignored so the id is refetched.
.remote_read_cache <- function(resolver, path, ttl) {
  if (!file.exists(path)) {
    return(NULL)
  }
  cached <- tryCatch(
    jsonlite::fromJSON(path, simplifyVector = FALSE),
    error = function(e) NULL
  )
  if (is.null(cached) || is.null(cached$status)) {
    return(NULL)
  }
  cached_at <- if (!is.null(cached$fetched_at)) {
    as.character(cached$fetched_at)
  } else {
    NA_character_
  }
  if (.is_stale(cached_at, ttl)) {
    return(NULL)
  }
  exists <- tryCatch(
    resolver$exists(cached$status, cached$body),
    biobouncer_error_remote = function(e) NULL
  )
  if (is.null(exists)) {
    return(NULL)
  }
  list(
    status = cached$status,
    body = cached$body,
    fetched_at = cached_at,
    exists = exists
  )
}

# Resolve one id, reading an on-disk cached response when present and definitive.
# exists() raises for an indeterminate status or an unreadable 200 body, so it
# runs before the cache write and such a response is never cached. A corrupt
# cache file is ignored and refetched, as is one older than BIOBOUNCER_REMOTE_TTL
# seconds or one whose existence check raises; refresh skips the cache outright.
# The returned fetched_at is the UTC stamp of the response the
# answer came from, fresh or cached, so a caller can report when the check
# happened. The cache is keyed only by id; species is compared at read time
# against the cached body, so a mismatch is a FALSE answer, not a cache miss.
.remote_lookup <- function(
  resolver,
  source,
  id,
  species = NULL,
  refresh = FALSE,
  on_error = "raise"
) {
  path <- .remote_cache_path(resolver$name, resolver$subkey(source), id)
  resp <- NULL
  fetched_at <- NA_character_
  if (!refresh) {
    cached <- .remote_read_cache(resolver, path, .remote_ttl())
    if (!is.null(cached)) {
      resp <- list(status = cached$status, body = cached$body)
      fetched_at <- cached$fetched_at
      exists <- cached$exists
    }
  }
  if (is.null(resp)) {
    url <- resolver$url(source, id)
    # An unreachable or undecidable id aborts with class biobouncer_error_remote.
    # Under on_error = "indeterminate" that becomes an indeterminate answer for
    # this id alone, and is never cached, so the rest of the batch still runs.
    out <- tryCatch(
      {
        r <- if (!is.null(resolver$body)) {
          .remote_http_post(url, resolver$body(source, id))
        } else {
          .remote_http_get(url)
        }
        list(resp = r, exists = resolver$exists(r$status, r$body))
      },
      biobouncer_error_remote = function(e) {
        if (!identical(on_error, "indeterminate")) {
          stop(e)
        }
        list(error = conditionMessage(e))
      }
    )
    if (!is.null(out$error)) {
      return(list(
        valid = NA,
        suggestion = NULL,
        fetched_at = .utc_stamp(),
        error = out$error,
        reason = NA_character_
      ))
    }
    resp <- out$resp
    exists <- out$exists
    fetched_at <- .utc_stamp()
    dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
    .atomic_write_lines(
      jsonlite::toJSON(
        list(
          status = resp$status,
          body = resolver$cache_body(resp$status, resp$body),
          url = .redact_url(url),
          fetched_at = fetched_at
        ),
        auto_unbox = TRUE,
        null = "null"
      ),
      path
    )
  }
  verdict <- .remote_verdict(resolver, source, id, resp, exists, species)
  verdict$fetched_at <- fetched_at
  verdict$error <- NA_character_
  verdict
}

# The result of one decided response, as list(valid, suggestion, reason). An
# absent id is "species_mismatch" when its own prefix names another species
# than the one asked for (Ensembl), which outranks "not_found"; else
# "not_current" when the resolver's inactive() says the source still knows it,
# else "not_found". An id that exists is "species_mismatch" when the resolver's
# species check fails (before retirement, so a secondary accession of another
# organism gets no suggestion), "not_current" when it is retired, with or
# without a successor, and valid otherwise. Mirrors _verdict() in the Python
# package; a cached response gives the same reason as a fresh one.
.remote_verdict <- function(resolver, source, id, resp, exists, species) {
  invalid <- function(reason, suggestion = NULL) {
    list(valid = FALSE, suggestion = suggestion, reason = reason)
  }
  if (!isTRUE(exists)) {
    if (!.species_ok(source, id, species)) {
      return(invalid("species_mismatch"))
    }
    if (.resolver_inactive(resolver, resp$status, resp$body)) {
      return(invalid("not_current"))
    }
    return(invalid("not_found"))
  }
  if (!isTRUE(resolver$species_ok(source, id, resp$body, species))) {
    return(invalid("species_mismatch"))
  }
  ret <- resolver$retired(source, id, resp$body)
  if (isTRUE(ret$retired)) {
    return(invalid("not_current", ret$successor))
  }
  list(valid = TRUE, suggestion = NULL, reason = NA_character_)
}

# Whether a resolver says an absent id is an inactive record it still knows.
# FALSE for a resolver with no inactive() hook.
.resolver_inactive <- function(resolver, status, body) {
  is.function(resolver$inactive) && isTRUE(resolver$inactive(status, body))
}

# Whether an id already has a fresh (not stale, per BIOBOUNCER_REMOTE_TTL) cache
# entry, so a concurrent prefetch can skip it.
.remote_cache_is_fresh <- function(resolver, source, id, ttl) {
  path <- .remote_cache_path(resolver$name, resolver$subkey(source), id)
  !is.null(.remote_read_cache(resolver, path, ttl))
}

# Fetch the cache-missing ids concurrently with curl::multi_run and write each
# one's cache file, so the sequential per-id resolver then reads them without
# touching the network again. Live path only. Requests to an NCBI host start no
# closer together than .rate_limit() allows. A failed or undecidable fetch is
# left uncached, and the sequential path refetches it and applies on_error, so
# this only reorders I/O and never changes an answer. Mirrors the ThreadPool
# concurrency in the Python package.
.prefetch_concurrent <- function(resolver, source, ids, workers) {
  ttl <- .remote_ttl()
  need <- ids[
    !vapply(
      ids,
      function(id) .remote_cache_is_fresh(resolver, source, id, ttl),
      logical(1)
    )
  ]
  if (!length(need)) {
    return(invisible())
  }
  if (interactive() && length(need) >= 50L) {
    cli::cli_inform(
      "Checking {length(need)} ids remotely over {workers} connections ..."
    )
  }
  fetched <- new.env(parent = emptyenv())
  pool <- curl::new_pool(total_con = workers, host_con = workers)
  # While a rate-limited host waits for its next slot, the transfers already
  # added keep running, so the spacing does not stall the batch.
  drive <- function(seconds) {
    started <- .monotonic()
    curl::multi_run(timeout = seconds, pool = pool)
    left <- seconds - (.monotonic() - started)
    if (left > 0) {
      Sys.sleep(left)
    }
  }
  for (id in need) {
    local({
      this_id <- id
      url <- resolver$url(source, this_id)
      .rate_limit(url, sleep = drive)
      handle <- curl::new_handle(useragent = .remote_user_agent(), timeout = 30)
      curl::handle_setheaders(handle, "Accept" = "application/json")
      curl::multi_add(
        handle,
        done = function(resp) {
          assign(
            this_id,
            list(
              url = url,
              status = resp$status_code,
              body = .remote_parse_body(rawToChar(resp$content))
            ),
            envir = fetched
          )
        },
        # A failed handle is left uncached; the sequential path refetches it.
        fail = function(msg) NULL,
        pool = pool
      )
    })
  }
  curl::multi_run(pool = pool)
  for (id in need) {
    if (!exists(id, envir = fetched, inherits = FALSE)) {
      next
    }
    f <- get(id, envir = fetched)
    # Only cache a status the resolver can decide; an undecidable one aborts, so
    # skip it and let the sequential path refetch and apply on_error.
    ok <- tryCatch(
      {
        resolver$exists(f$status, f$body)
        TRUE
      },
      biobouncer_error_remote = function(e) FALSE
    )
    if (!ok) {
      next
    }
    path <- .remote_cache_path(resolver$name, resolver$subkey(source), id)
    dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
    .atomic_write_lines(
      jsonlite::toJSON(
        list(
          status = f$status,
          body = resolver$cache_body(f$status, f$body),
          url = .redact_url(f$url),
          fetched_at = .utc_stamp()
        ),
        auto_unbox = TRUE,
        null = "null"
      ),
      path
    )
  }
  invisible()
}

# Batch a resolver over a set of ids, returning a named list of the per-id
# list(valid, suggestion, reason, fetched_at, error) results. valid is TRUE only
# when the id exists, is current, and matches the requested species, and NA when
# the lookup could not be decided under on_error = "indeterminate". suggestion
# is a retired id's successor or NULL; reason is why an invalid id failed (see
# .remote_verdict()), else NA; fetched_at is when its response was retrieved;
# error is the failure message of an undecided lookup, else NA.
.resolve_ids <- function(
  resolver,
  source,
  ids,
  species,
  refresh = FALSE,
  on_error = "raise"
) {
  # Concurrency is live-path only: with a test transport set, or one worker, or
  # a refresh (which ignores the cache anyway), stay sequential so every offline
  # fixture and shared test case remains deterministic.
  workers <- .remote_workers()
  transport <- getOption("biobouncer.remote_transport", NULL)
  if (
    workers > 1L &&
      is.null(transport) &&
      !refresh &&
      length(ids) > 1L
  ) {
    .prefetch_concurrent(resolver, source, ids, workers)
  }
  results <- lapply(
    ids,
    function(id) {
      .remote_lookup(resolver, source, id, species, refresh, on_error)
    }
  )
  names(results) <- ids
  results
}

# How to answer each distinct input, as list(plan, lookup, form). plan is "id"
# for a well-formed input with no surrounding whitespace, "repair" for an input
# whose format repair is looked up, and "none" for an input with no repair.
# form is the normalized form (for "id") or the repair candidate (for "repair",
# the trimmed value's normalized form or its case, padding, or CURIE fix);
# lookup is its base id, which the resolver checks. Mirrors _plan() in the
# Python package.
.remote_plan <- function(source, uniq) {
  trimmed <- .trim_id(uniq)
  form <- .canonical_form(source, trimmed)
  is_id <- trimmed == uniq & !is.na(form)
  fix <- is.na(form)
  form[fix] <- .suggest_many(source, trimmed[fix])
  plan <- ifelse(is_id, "id", ifelse(is.na(form), "none", "repair"))
  list(plan = plan, lookup = .base_id(source, form), form = form)
}

# The suggestion kind of a resolver's successor for a looked-up id.
.successor_kind <- function(resolver, id, successor) {
  if (is.function(resolver$successor_kind)) {
    resolver$successor_kind(id, successor)
  } else {
    "replaced"
  }
}

# Live existence results. Mirrors .cache_verdicts, batching lookups into one
# resolver pass over the distinct base ids that need checking. A well-formed
# input is looked up by its base id: one that exists is valid with its
# normalized form, and one that exists but is retired is invalid with its
# successor as the suggestion. An input with surrounding whitespace, or one that
# fails the pattern, is invalid; its format repair is looked up, and when the
# repair exists it is the suggestion (kind "format"), or when it is retired its
# successor is. A repair whose lookup fails leaves the input invalid with no
# suggestion. When a species is given, an id that exists but belongs to a
# different species is not valid. The version element carries each id's fetch
# timestamp, NA where nothing was fetched. refresh skips any cached response and
# refetches. Under on_error = "indeterminate" a well-formed id whose lookup
# could not complete is NA with the failure in error.
#
# The reason of an input with whitespace, or one that fails the pattern, is
# "wrong_prefix" or "malformed" whatever its repair's lookup gives. A
# well-formed input takes the reason of its own lookup (see .remote_verdict()),
# except that a successor of kind "format" (a genenames case answer) makes it
# "malformed".
.remote_verdicts <- function(
  source,
  x,
  is_na,
  species = NULL,
  refresh = FALSE,
  on_error = "raise"
) {
  resolver <- .get_resolver(source)
  uniq <- unique(x[!is_na])
  p <- .remote_plan(source, uniq)
  need <- sort(unique(p$lookup[!is.na(p$lookup)]), method = "radix")
  results <- if (length(need)) {
    .resolve_ids(resolver, source, need, species, refresh, on_error)
  } else {
    list()
  }

  m <- length(uniq)
  v <- list(
    valid = rep(FALSE, m),
    normalized = rep(NA_character_, m),
    suggestion = rep(NA_character_, m),
    kind = rep(NA_character_, m),
    reason = rep(NA_character_, m),
    version = rep(NA_character_, m),
    error = rep(NA_character_, m)
  )
  shaped <- p$plan != "id"
  v$reason[shaped] <- .malformed_reason(source, uniq[shaped])
  for (j in seq_len(m)) {
    if (p$plan[j] == "none") {
      next
    }
    res <- results[[p$lookup[j]]]
    v$version[j] <- res$fetched_at
    successor <- res$suggestion
    if (p$plan[j] == "id") {
      if (!is.na(res$error)) {
        # The id's own lookup could not be determined; leave it indeterminate.
        v$valid[j] <- NA
        v$error[j] <- res$error
      } else if (isTRUE(res$valid)) {
        v$valid[j] <- TRUE
        v$normalized[j] <- p$form[j]
      } else {
        v$reason[j] <- res$reason
        if (!is.null(successor)) {
          v$suggestion[j] <- successor
          v$kind[j] <- .successor_kind(resolver, p$lookup[j], successor)
          # A case answer (kind "format") means the id was written in the
          # wrong case, which outranks the lookup's own reason.
          if (identical(v$kind[j], "format")) {
            v$reason[j] <- "malformed"
          }
        }
      }
    } else if (is.na(res$error) && isTRUE(res$valid)) {
      # A malformed input is invalid regardless. Its repair is suggested when it
      # exists, or its successor when the repair is retired.
      v$suggestion[j] <- p$form[j]
      v$kind[j] <- "format"
    } else if (is.na(res$error) && !is.null(successor)) {
      v$suggestion[j] <- successor
      v$kind[j] <- .successor_kind(resolver, p$lookup[j], successor)
    }
  }
  out <- .fan_out(x, is_na, uniq, v)
  pos <- which(!is_na)
  slot <- match(x[pos], uniq)
  out$version <- rep(NA_character_, length(x))
  out$version[pos] <- v$version[slot]
  out$error <- rep(NA_character_, length(x))
  out$error[pos] <- v$error[slot]
  out
}
