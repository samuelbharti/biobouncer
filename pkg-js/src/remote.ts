// Remote mode: live existence checks against source web services. Mirrors
// pkg-py/src/biobouncer/_remote.py. Network I/O is async in JS, so the remote
// path is async (checkIdAsync) while the offline modes stay synchronous.
//
// The transport is injectable: the default uses global fetch; the conformance
// suite injects a fixture-backed transport. Only inputs that pass the offline
// grammar (or a grammar-valid suggestion candidate) are ever looked up.

// A named import so the bundler pulls in only the version, not all of package.json.
import { version } from "../package.json";
import { cacheDir } from "./cache";
import { NoResolverError, RemoteError } from "./errors";
import {
  emitWarning,
  env,
  HAS_FS,
  join,
  readTextIfExists,
  sha256Hex,
  writeTextEnsuringDir,
} from "./io";
import {
  baseId,
  canonicalForm,
  FORMAT,
  MALFORMED,
  malformedReason,
  NOT_CURRENT,
  NOT_FOUND,
  REPLACED,
  type Reason,
  SPECIES_MISMATCH,
  type SuggestionKind,
  speciesEntry,
  speciesOk,
  suggest,
  trim,
} from "./pattern";
import type { SourceSpec } from "./registry";

/** A single HTTP response: an integer status and the parsed JSON body (or null). */
export interface RemoteResponse {
  status: number;
  body: unknown | null;
}

/**
 * The injectable transport. Resolvers rely only on status and parsed body. A
 * body given as a JSON string is parsed. A transport that throws is retried like
 * a network failure and then reported as a RemoteError.
 */
export interface RemoteTransport {
  get(url: string, timeout?: number): Promise<RemoteResponse>;
  post(url: string, body: string, timeout?: number): Promise<RemoteResponse>;
}

// The default transport uses global fetch, with tolerant JSON parsing and retry.

/** The User-Agent the default transport sends: the package name, version, and repo. */
const USER_AGENT = `biobouncer/${version} (+https://github.com/samuelbharti/biobouncer)`;

const TRANSIENT = new Set([429, 500, 502, 503, 504]);
const MAX_ATTEMPTS = 3;
const BACKOFF_MS = 500; // doubling each retry: 500, 1000

/** The current UTC time in the second-precision form R and Python stamp results with. */
export function utcStamp(): string {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

/** Parse a JSON body, tolerating an empty or non-JSON payload (an outage page). */
function parseText(text: string): unknown | null {
  if (!text.trim()) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/** Mask the NCBI key and email in a URL before it is cached or shown. */
function redactUrl(url: string): string {
  return url.replace(/([?&](?:api_key|email)=)[^&]*/g, "$1REDACTED");
}

// NCBI allows three requests a second without an API key. E-utilities lifts that
// to ten for a request that carries the key; other NCBI services, such as the
// dbSNP Variation API, do not read the key, so they stay at three a second.
// Other hosts are not gated. Matches Python's _min_interval_for.

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.toLowerCase();
  } catch {
    return "";
  }
}

const EUTILS_HOST = "eutils.ncbi.nlm.nih.gov";

/** Whether the query string of `url` has a non-empty `api_key`. */
function carriesApiKey(url: string): boolean {
  try {
    return Boolean(new URL(url).searchParams.get("api_key"));
  } catch {
    return false;
  }
}

/** Milliseconds between requests to `host`; `keyed` means the URL has `api_key`. */
export function minIntervalMs(host: string, keyed = false): number {
  if (host === "ncbi.nlm.nih.gov" || host.endsWith(".ncbi.nlm.nih.gov")) {
    return keyed && host === EUTILS_HOST ? 100 : 1000 / 3;
  }
  return 0;
}

const lastCall = new Map<string, number>();
const hostQueue = new Map<string, Promise<void>>();

/** Space out requests to a rate-limited host. Requests to one host queue in order. */
async function rateLimit(url: string): Promise<void> {
  const host = hostOf(url);
  const interval = minIntervalMs(host, carriesApiKey(url));
  if (interval <= 0) return;
  const previous = hostQueue.get(host) ?? Promise.resolve();
  const mine = previous.then(async () => {
    const last = lastCall.get(host);
    if (last !== undefined) {
      const wait = interval - (performance.now() - last);
      if (wait > 0) await sleep(wait);
    }
    lastCall.set(host, performance.now());
  });
  hostQueue.set(host, mine);
  await mine;
}

/** Python's urllib.parse.quote(s, safe=""): encodeURIComponent plus !'()*. */
function quoteAll(s: string): string {
  return encodeURIComponent(s).replace(
    /[!'()*]/g,
    (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`,
  );
}

/**
 * Extra E-utilities query parameters when NCBI_API_KEY is set, else "". The key
 * goes with tool=biobouncer and, when NCBI_EMAIL is set, the contact email, as in
 * Python's _ncbi_suffix. With no key the URL is unchanged, so fixtures still match.
 */
function ncbiSuffix(): string {
  const key = env("NCBI_API_KEY");
  if (!key) return "";
  const parts = [`api_key=${quoteAll(key)}`, "tool=biobouncer"];
  const email = env("NCBI_EMAIL");
  if (email) parts.push(`email=${quoteAll(email)}`);
  return `&${parts.join("&")}`;
}

async function fetchOnce(
  method: "GET" | "POST",
  url: string,
  body: string | undefined,
  timeout: number,
): Promise<RemoteResponse> {
  const headers: Record<string, string> = {
    "User-Agent": USER_AGENT,
    Accept: "application/json",
  };
  if (method === "POST") headers["Content-Type"] = "application/json";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout * 1000);
  try {
    const res = await fetch(url, { method, headers, body, signal: controller.signal });
    return { status: res.status, body: parseText(await res.text()) };
  } catch (e) {
    throw new RemoteError(`request to ${redactUrl(url)} failed: ${errorText(e)}`);
  } finally {
    clearTimeout(timer);
  }
}

// A network failure and a transient status both get the same backoff, as in R
// and Python. The last attempt is not followed by a sleep.
async function withRetry(fn: () => Promise<RemoteResponse>): Promise<RemoteResponse> {
  let lastRes: RemoteResponse | null = null;
  let lastErr: RemoteError | null = null;
  for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
    if (attempt > 0) await sleep(BACKOFF_MS * 2 ** (attempt - 1));
    try {
      const res = await fn();
      if (!TRANSIENT.has(res.status)) return res;
      lastRes = res;
      lastErr = null;
    } catch (e) {
      if (!(e instanceof RemoteError)) throw e;
      lastErr = e;
      lastRes = null;
    }
  }
  if (lastErr !== null) throw lastErr;
  if (lastRes === null) throw new RemoteError("no response");
  return lastRes;
}

const defaultTransport: RemoteTransport = {
  get: async (url, timeout = 30) => {
    await rateLimit(url);
    return withRetry(() => fetchOnce("GET", url, undefined, timeout));
  },
  post: async (url, body, timeout = 30) => {
    await rateLimit(url);
    return withRetry(() => fetchOnce("POST", url, body, timeout));
  },
};

let activeTransport: RemoteTransport = defaultTransport;

/** Replace the HTTP transport (used by tests to serve recorded fixtures). */
export function setRemoteTransport(t: RemoteTransport): void {
  activeTransport = t;
}

/** Restore the default fetch-based transport. */
export function resetRemoteTransport(): void {
  activeTransport = defaultTransport;
}

/**
 * Call the active transport. A custom transport that throws is retried with the
 * same backoff as a network failure, then reported as a RemoteError, so
 * onError "indeterminate" catches it. A string body is parsed as JSON.
 */
async function send(url: string, post: string | null): Promise<RemoteResponse> {
  const t = activeTransport;
  const call = () => (post !== null ? t.post(url, post) : t.get(url));
  let res: unknown;
  if (t === defaultTransport) {
    res = await call();
  } else {
    let lastErr: unknown = null;
    let ok = false;
    for (let attempt = 0; attempt < MAX_ATTEMPTS && !ok; attempt++) {
      if (attempt > 0) await sleep(BACKOFF_MS * 2 ** (attempt - 1));
      try {
        res = await call();
        ok = true;
      } catch (e) {
        lastErr = e;
      }
    }
    if (!ok) {
      if (lastErr instanceof RemoteError) throw lastErr;
      throw new RemoteError(
        `request to ${redactUrl(url)} failed: ${errorText(lastErr)}`,
      );
    }
  }
  const r = res as Partial<RemoteResponse> | null | undefined;
  if (r === null || typeof r !== "object" || !Number.isInteger(r.status)) {
    throw new RemoteError(`the transport gave no HTTP status for ${redactUrl(url)}`);
  }
  const body = typeof r.body === "string" ? parseText(r.body) : (r.body ?? null);
  return { status: r.status as number, body };
}

// Resolvers. Each one builds the request for an id and reads the existence
// verdict from the response.

interface Resolver {
  name: string;
  /** The cache and fixture subfolder: the ontology for OLS, a fixed name otherwise. */
  subkey(spec: SourceSpec): string;
  url(spec: SourceSpec, id: string): string;
  /** The existence verdict. Throws RemoteError when the answer is not readable. */
  exists(status: number, body: unknown): boolean;
  /** The smallest body that still gives the same verdict, for the disk cache. */
  cacheBody(status: number, body: unknown): unknown | null;
  body?(spec: SourceSpec, id: string): string;
  speciesOk?(
    spec: SourceSpec,
    id: string,
    body: unknown,
    species: string | null,
  ): boolean;
  /** For an id that exists: whether it is not current, and its successor. */
  retired?(spec: SourceSpec, id: string, body: unknown): [boolean, string | null];
  /** The suggestion kind of a successor; "replaced" when a resolver does not say. */
  successorKind?(id: string, successor: string): SuggestionKind;
  /**
   * For an id `exists` reported absent: whether the source still knows it as an
   * inactive record (reason "not_current") and not as an unknown id (reason
   * "not_found"). False when a resolver does not say.
   */
  inactive?(status: number, body: unknown): boolean;
}

function conf(spec: SourceSpec): Record<string, unknown> {
  return (spec.remote ?? {}) as Record<string, unknown>;
}

function isObject(v: unknown): v is Record<string, unknown> {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function obj(v: unknown): Record<string, unknown> {
  return isObject(v) ? v : {};
}

/** A number, or a string holding a whole number, as a number; else null. */
function countOf(v: unknown, numericString: boolean): number | null {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (numericString && typeof v === "string" && /^\s*[+-]?\d+\s*$/.test(v)) {
    return Number(v);
  }
  return null;
}

function unreadable(service: string, field: string): RemoteError {
  return new RemoteError(
    `${service} answered 200 without a readable ${field}, so the id could not be checked`,
  );
}

function existsBy404(status: number): boolean {
  if (status === 200) return true;
  if (status === 404) return false;
  throw new RemoteError(`remote source returned unexpected status ${status}`);
}

/** Take the substring after the last "/", then turn the first "_" into ":". */
function normalizeObo(value: unknown): string | null {
  if (typeof value !== "string" || value === "") return null;
  const tail = value.slice(value.lastIndexOf("/") + 1);
  return tail.replace("_", ":");
}

function noBody(): null {
  return null;
}

function statusOnly(
  name: string,
  subkey: string,
  url: (spec: SourceSpec, id: string) => string,
): Resolver {
  return { name, subkey: () => subkey, url, exists: existsBy404, cacheBody: noBody };
}

// OLS (16 ontologies)
function olsOboId(spec: SourceSpec, id: string): string {
  const prefix = conf(spec).obo_prefix;
  if (typeof prefix === "string" && prefix)
    return `${prefix}:${id.split(":").slice(1).join(":") || id}`;
  return id;
}
function olsCount(body: unknown): number {
  const n = countOf(obj(obj(body).page).totalElements, false);
  if (n === null) throw unreadable("OLS", "page.totalElements");
  return n;
}
function olsTerm(body: unknown): Record<string, unknown> | null {
  const terms = obj(obj(body)._embedded).terms;
  if (Array.isArray(terms) && terms.length > 0) return obj(terms[0]);
  return null;
}

// dbSNP: a 200 answer carries one of these blocks; anything else is unreadable.
const DBSNP_BLOCKS = [
  "primary_snapshot_data",
  "merged_snapshot_data",
  "withdrawn_snapshot_data",
] as const;
function dbsnpMergedInto(body: unknown): string | null {
  const merged = obj(obj(body).merged_snapshot_data).merged_into;
  if (Array.isArray(merged) && merged.length > 0) return String(merged[0]);
  return null;
}
function dbsnpHas(body: unknown, block: string): boolean {
  return obj(body)[block] != null;
}

// Mutalyzer: the error code for a reference sequence it could not retrieve.
const MUTALYZER_RETRIEVAL = "ERETR";

/** The `code` of each error in a 422 body (`custom.errors`). */
function mutalyzerErrorCodes(body: unknown): string[] {
  const errors = obj(obj(body).custom).errors;
  if (!Array.isArray(errors)) return [];
  return errors
    .filter((e) => isObject(e) && "code" in e)
    .map((e) => String((e as Record<string, unknown>).code));
}

// genenames: the first doc of a 200 answer, when its status is Approved.
function genenamesFound(body: unknown): number {
  const n = countOf(obj(obj(body).response).numFound, true);
  if (n === null) throw unreadable("genenames.org", "response.numFound");
  return n;
}
function genenamesApprovedDoc(body: unknown): Record<string, unknown> | null {
  if (genenamesFound(body) < 1) return null;
  const docs = obj(obj(body).response).docs;
  if (!Array.isArray(docs) || docs.length === 0) return null;
  const doc = obj(docs[0]);
  return String(doc.status) === "Approved" ? doc : null;
}

const RESOLVERS: Record<string, Resolver> = {
  ols: {
    name: "ols",
    subkey: (spec) => String(conf(spec).ols_ontology),
    url: (spec, id) =>
      `https://www.ebi.ac.uk/ols4/api/ontologies/${String(conf(spec).ols_ontology)}/terms?obo_id=${olsOboId(spec, id)}`,
    exists: (status, body) => {
      if (status === 200) return olsCount(body) >= 1;
      if (status === 404) return false;
      throw new RemoteError(`OLS returned unexpected status ${status}`);
    },
    cacheBody: (status, body) => {
      if (status !== 200) return null;
      const term = olsTerm(body) ?? {};
      return {
        page: { totalElements: olsCount(body) },
        _embedded: {
          terms: [
            {
              is_obsolete: Boolean(term.is_obsolete),
              term_replaced_by: term.term_replaced_by ?? null,
            },
          ],
        },
      };
    },
    retired: (_spec, _id, body) => {
      const term = olsTerm(body);
      if (term?.is_obsolete) return [true, normalizeObo(term.term_replaced_by)];
      return [false, null];
    },
  },

  ensembl: {
    name: "ensembl",
    subkey: () => "id",
    url: (_spec, id) =>
      `https://rest.ensembl.org/lookup/id/${id}?content-type=application/json`,
    exists: (status) => {
      if (status === 200) return true;
      if (status === 400 || status === 404) return false;
      throw new RemoteError(`Ensembl returned unexpected status ${status}`);
    },
    cacheBody: noBody,
    speciesOk: (spec, id, _body, species) => speciesOk(spec, id, species),
  },

  uniprot: {
    name: "uniprot",
    subkey: () => "uniprotkb",
    url: (_spec, id) => `https://rest.uniprot.org/uniprotkb/${id}.json`,
    exists: (status, body) => {
      if (status === 200) {
        const t = obj(body).entryType;
        if (typeof t !== "string") throw unreadable("UniProt", "entryType");
        return t.startsWith("UniProtKB");
      }
      if (status === 404) return false;
      throw new RemoteError(`UniProt returned unexpected status ${status}`);
    },
    cacheBody: (status, body) => {
      if (status !== 200) return null;
      const b = obj(body);
      const out: Record<string, unknown> = {};
      if (typeof b.primaryAccession === "string")
        out.primaryAccession = b.primaryAccession;
      out.entryType = b.entryType;
      out.organism = { taxonId: obj(b.organism).taxonId ?? null };
      return out;
    },
    speciesOk: (spec, _id, body, species) => uniprotSpeciesOk(spec, body, species),
    // A secondary accession answers with its primary entry, which is suggested.
    retired: (_spec, id, body) => {
      const primary = obj(body).primaryAccession;
      if (typeof primary === "string" && primary !== "" && primary !== id)
        return [true, primary];
      return [false, null];
    },
    // Called only for an id exists() reported absent. A 200 answer is then an
    // entry UniProt knows that is no longer active, such as entryType
    // "Inactive"; a 404 is an unknown accession.
    inactive: (status) => status === 200,
  },

  // Mutalyzer normalizes a valid variant (200) and rejects one that is not
  // consistent with its reference (422): a wrong reference base or residue, or a
  // coordinate out of range. A 422 whose errors include ERETR means the reference
  // could not be retrieved, which says nothing about the variant, so it gives no
  // answer and is never cached.
  mutalyzer: {
    name: "mutalyzer",
    subkey: () => "normalize",
    url: (_spec, id) => `https://mutalyzer.nl/api/normalize/${quoteAll(id)}`,
    exists: (status, body) => {
      if (status === 200) return true;
      if (status === 422) {
        if (mutalyzerErrorCodes(body).includes(MUTALYZER_RETRIEVAL)) {
          throw new RemoteError(
            "Mutalyzer could not retrieve the reference sequence (ERETR).",
          );
        }
        return false;
      }
      throw new RemoteError(`Mutalyzer returned unexpected status ${status}`);
    },
    cacheBody: noBody,
  },

  dbsnp: {
    name: "dbsnp",
    subkey: () => "refsnp",
    url: (_spec, id) => {
      const number = id.slice(0, 2).toLowerCase() === "rs" ? id.slice(2) : id;
      return `https://api.ncbi.nlm.nih.gov/variation/v0/refsnp/${number}`;
    },
    exists: (status, body) => {
      if (status === 200) {
        if (!DBSNP_BLOCKS.some((b) => dbsnpHas(body, b)))
          throw unreadable("dbSNP", "snapshot block");
        return true;
      }
      if (status === 404) return false;
      throw new RemoteError(`dbSNP returned unexpected status ${status}`);
    },
    // Keep the merge pointer, or a marker of the block the record had.
    cacheBody: (status, body) => {
      if (status !== 200) return null;
      const target = dbsnpMergedInto(body);
      if (target !== null) return { merged_snapshot_data: { merged_into: [target] } };
      for (const block of [
        "withdrawn_snapshot_data",
        "primary_snapshot_data",
        "merged_snapshot_data",
      ]) {
        if (dbsnpHas(body, block)) return { [block]: {} };
      }
      return null;
    },
    // A merged rsID points to its primary id. A withdrawn one is not current and
    // has no successor.
    retired: (_spec, _id, body) => {
      const target = dbsnpMergedInto(body);
      if (target !== null) return [true, `rs${target}`];
      if (dbsnpHas(body, "withdrawn_snapshot_data")) return [true, null];
      return [false, null];
    },
  },

  interpro: {
    name: "interpro",
    subkey: (spec) => String(conf(spec).interpro_db),
    url: (spec, id) =>
      `https://www.ebi.ac.uk/interpro/api/entry/${String(conf(spec).interpro_db)}/${id}`,
    exists: (status) => {
      if (status === 200) return true;
      if (status === 204 || status === 404) return false;
      throw new RemoteError(`InterPro returned unexpected status ${status}`);
    },
    cacheBody: noBody,
  },

  pdb: statusOnly(
    "pdb",
    "entry",
    (_s, id) => `https://data.rcsb.org/rest/v1/core/entry/${id}`,
  ),
  chembl: statusOnly(
    "chembl",
    "lookup",
    (_s, id) => `https://www.ebi.ac.uk/chembl/api/data/chembl_id_lookup/${id}.json`,
  ),
  reactome: statusOnly(
    "reactome",
    "query",
    (_s, id) => `https://reactome.org/ContentService/data/query/${id}`,
  ),
  rfam: statusOnly(
    "rfam",
    "family",
    (_s, id) => `https://rfam.org/family/${id}?content-type=application/json`,
  ),
  uniparc: statusOnly(
    "uniparc",
    "uniparc",
    (_s, id) => `https://rest.uniprot.org/uniparc/${id}.json`,
  ),
  complexportal: statusOnly(
    "complexportal",
    "complex",
    (_s, id) => `https://www.ebi.ac.uk/intact/complex-ws/complex/${id}`,
  ),
  wikipathways: statusOnly(
    "wikipathways",
    "pathways",
    (_s, id) =>
      `https://www.wikipathways.org/wikipathways-assets/pathways/${id}/${id}.gpml`,
  ),
  prosite: statusOnly(
    "prosite",
    "entry",
    (_s, id) => `https://prosite.expasy.org/${id}`,
  ),

  refseq: {
    name: "refseq",
    subkey: () => "esummary",
    url: (_spec, id) =>
      `https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=${refseqDb(id)}&id=${id}&retmode=json${ncbiSuffix()}`,
    exists: (status, body) => {
      if (status !== 200)
        throw new RemoteError(`RefSeq returned unexpected status ${status}`);
      const result = obj(body).result;
      if (!isObject(result)) throw unreadable("NCBI esummary", "result");
      const uids = result.uids;
      return Array.isArray(uids) && uids.length >= 1;
    },
    cacheBody: (status, body) => {
      if (status !== 200) return null;
      const uids = obj(obj(body).result).uids;
      return { result: { uids: Array.isArray(uids) ? [...uids] : [] } };
    },
  },

  clinvar: {
    name: "clinvar",
    subkey: () => "esearch",
    url: (_spec, id) =>
      `https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=clinvar&term=${id}&retmode=json${ncbiSuffix()}`,
    exists: (status, body) => {
      if (status !== 200)
        throw new RemoteError(`ClinVar returned unexpected status ${status}`);
      const count = countOf(obj(obj(body).esearchresult).count, true);
      if (count === null) throw unreadable("NCBI esearch", "esearchresult.count");
      return count >= 1;
    },
    cacheBody: (status, body) => {
      if (status !== 200) return null;
      const count = countOf(obj(obj(body).esearchresult).count, true) ?? 0;
      return { esearchresult: { count: String(count) } };
    },
  },

  mirbase: {
    name: "mirbase",
    subkey: () => "rnacentral",
    url: (_spec, id) =>
      `https://www.ebi.ac.uk/ebisearch/ws/rest/rnacentral?query=${id}&format=json`,
    exists: (status, body) => {
      if (status !== 200)
        throw new RemoteError(`EBI Search returned unexpected status ${status}`);
      const n = countOf(obj(body).hitCount, true);
      if (n === null) throw unreadable("EBI Search", "hitCount");
      return n >= 1;
    },
    cacheBody: (status, body) => {
      if (status !== 200) return null;
      return { hitCount: countOf(obj(body).hitCount, true) ?? 0 };
    },
  },

  genenames: {
    name: "genenames",
    subkey: () => "symbol",
    url: (_spec, id) => `https://rest.genenames.org/fetch/symbol/${id}`,
    exists: (status, body) => {
      if (status === 200) {
        const doc = genenamesApprovedDoc(body);
        if (doc === null) return false;
        if (typeof doc.symbol !== "string" || doc.symbol === "")
          throw unreadable("genenames.org", "symbol");
        return true;
      }
      if (status === 404) return false;
      throw new RemoteError(`genenames returned unexpected status ${status}`);
    },
    cacheBody: (status, body) => {
      if (status !== 200) return null;
      const resp = obj(obj(body).response);
      const docs = Array.isArray(resp.docs) ? resp.docs : [];
      const first = obj(docs[0]);
      const kept =
        docs.length > 0
          ? [{ symbol: first.symbol ?? null, status: first.status ?? null }]
          : [];
      return { response: { numFound: resp.numFound ?? null, docs: kept } };
    },
    // genenames matches a symbol without case. When the approved spelling
    // differs from the input, the input is not the approved symbol; suggest it.
    retired: (_spec, id, body) => {
      const symbol = genenamesApprovedDoc(body)?.symbol;
      if (typeof symbol === "string" && symbol !== id) return [true, symbol];
      return [false, null];
    },
    // A successor that differs from the input only by case is a format fix.
    successorKind: (id, successor) =>
      successor.toLowerCase() === id.toLowerCase() ? FORMAT : REPLACED,
  },

  opentargets: {
    name: "opentargets",
    subkey: () => "target",
    url: () => "https://api.platform.opentargets.org/api/v4/graphql",
    body: (_spec, id) =>
      JSON.stringify({
        query:
          "query biobouncer($ensemblId: String!) { target(ensemblId: $ensemblId) { id } }",
        variables: { ensemblId: id },
      }),
    exists: (status, body) => {
      if (status !== 200)
        throw new RemoteError(`Open Targets returned unexpected status ${status}`);
      const errors = obj(body).errors;
      if (Array.isArray(errors) && errors.length > 0) {
        const first = obj(errors[0]).message;
        throw new RemoteError(
          `Open Targets answered 200 with errors: ${typeof first === "string" ? first : "unknown error"}`,
        );
      }
      const data = obj(body).data;
      if (!isObject(data)) throw unreadable("Open Targets", "data");
      return data.target != null;
    },
    cacheBody: (status, body) => {
      if (status !== 200) return null;
      const target = obj(obj(body).data).target;
      return { data: { target: isObject(target) ? { id: target.id ?? null } : null } };
    },
  },
};

function refseqDb(id: string): string {
  const prefix = (id.split("_")[0] ?? "").toUpperCase();
  return ["AP", "NP", "WP", "XP", "YP", "ZP"].includes(prefix) ? "protein" : "nuccore";
}

/**
 * Whether a UniProt entry's organism matches the requested species, a canonical
 * name already checked against the species map. No species, a source without
 * the organism scheme, or a body with no organism taxon id all pass.
 */
function uniprotSpeciesOk(
  spec: SourceSpec,
  body: unknown,
  species: string | null,
): boolean {
  const entry = speciesEntry(spec, species);
  if (entry === null) return true;
  if (spec.species?.scheme !== "uniprot_organism") return true;
  const expected = entry.taxon;
  if (expected === undefined || expected === null) return true;
  const bodyTaxon = obj(obj(body).organism).taxonId;
  if (bodyTaxon === undefined || bodyTaxon === null) return true;
  const got = Number(bodyTaxon);
  return Number.isFinite(got) ? got === expected : true;
}

function getResolver(spec: SourceSpec): Resolver {
  const name = conf(spec).resolver;
  const resolver = typeof name === "string" ? RESOLVERS[name] : undefined;
  if (resolver === undefined) {
    throw new NoResolverError(`no remote resolver for ${spec.key}`);
  }
  return resolver;
}

/** Throw NoResolverError when a source has no remote resolver. */
export function requireResolver(spec: SourceSpec): void {
  getResolver(spec);
}

/**
 * The outcome of one id's remote lookup. `reason` is null for a valid id or a
 * failed lookup, else "species_mismatch", "not_current", or "not_found".
 */
interface Lookup {
  valid: boolean;
  successor: string | null;
  error: string | null;
  fetchedAt: string | null;
  reason: Reason | null;
}

// The on-disk response cache (Node-only). A remote response is cached under the
// cache dir so a repeat check of the same id does not hit the network. The cache
// is local and per-language; it never changes a verdict, which is always
// recomputed from the cached status and body, with species compared at read time.
// An indeterminate response is never cached. The browser build has no disk, so it
// skips the cache.

/** Every character outside [A-Za-z0-9._-] becomes "_", as in R and Python. */
export function safeIdent(id: string): string {
  return id.replace(/[^A-Za-z0-9._-]/g, "_");
}

/**
 * The cache file name for an id: its safe form plus the first 12 hex characters
 * of the SHA-256 of the exact id, so ids that share a safe form, or differ only by
 * case, never share a file.
 */
export function remoteCacheName(id: string): string {
  return `${safeIdent(id)}-${sha256Hex(id).slice(0, 12)}.json`;
}

let ttlWarned = false;
const TTL_NUMBER = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;

/** BIOBOUNCER_REMOTE_TTL in seconds; 0 (no expiry) when unset or not usable. */
function remoteTtlSeconds(): number {
  const raw = env("BIOBOUNCER_REMOTE_TTL");
  if (raw === undefined || raw === "") return 0;
  const trimmed = raw.trim();
  const v = TTL_NUMBER.test(trimmed) ? Number(trimmed) : Number.NaN;
  if (Number.isFinite(v) && v >= 0) return v;
  if (!ttlWarned) {
    ttlWarned = true;
    emitWarning(
      `BIOBOUNCER_REMOTE_TTL=${JSON.stringify(raw)} is not a non-negative number of seconds; cached remote responses will not expire`,
    );
  }
  return 0;
}

function isStale(fetchedAt: unknown): boolean {
  const ttl = remoteTtlSeconds();
  if (ttl <= 0) return false;
  if (typeof fetchedAt !== "string") return true;
  const t = Date.parse(fetchedAt);
  if (Number.isNaN(t)) return true;
  return (Date.now() - t) / 1000 > ttl;
}

function cachePathFor(resolver: Resolver, spec: SourceSpec, id: string): string | null {
  if (!HAS_FS) return null;
  return join(
    cacheDir(),
    "remote",
    resolver.name,
    resolver.subkey(spec),
    remoteCacheName(id),
  );
}

function readRemoteCache(
  path: string,
): { status: number; body: unknown; fetchedAt: string | null } | null {
  try {
    const text = readTextIfExists(path);
    if (text === null) return null;
    const rec = JSON.parse(text) as {
      status?: unknown;
      body?: unknown;
      fetched_at?: unknown;
    };
    if (!isObject(rec) || !Number.isInteger(rec.status)) return null;
    if (isStale(rec.fetched_at)) return null;
    return {
      status: rec.status as number,
      body: rec.body ?? null,
      fetchedAt: typeof rec.fetched_at === "string" ? rec.fetched_at : null,
    };
  } catch {
    return null;
  }
}

function writeRemoteCache(
  path: string,
  url: string,
  status: number,
  body: unknown | null,
  fetchedAt: string,
): void {
  try {
    const record = { status, body, url: redactUrl(url), fetched_at: fetchedAt };
    writeTextEnsuringDir(path, JSON.stringify(record));
  } catch {
    // Best effort: a cache-write failure never fails a valid lookup.
  }
}

/**
 * Turn a (status, body) into a verdict. exists() throws when there is no answer.
 * An absent id whose own prefix names another species than the one asked for
 * (Ensembl) is "species_mismatch", which outranks "not_found". For an id that
 * exists, the species check comes before retirement.
 */
function verdictFrom(
  resolver: Resolver,
  spec: SourceSpec,
  id: string,
  species: string | null,
  status: number,
  body: unknown,
  fetchedAt: string | null,
): Lookup {
  const invalid = (reason: Reason, successor: string | null = null): Lookup => ({
    valid: false,
    successor,
    error: null,
    fetchedAt,
    reason,
  });
  if (!resolver.exists(status, body)) {
    if (!speciesOk(spec, id, species)) return invalid(SPECIES_MISMATCH);
    if (resolver.inactive?.(status, body)) return invalid(NOT_CURRENT);
    return invalid(NOT_FOUND);
  }
  if (resolver.speciesOk && !resolver.speciesOk(spec, id, body, species)) {
    return invalid(SPECIES_MISMATCH);
  }
  if (resolver.retired) {
    const [isRetired, successor] = resolver.retired(spec, id, body);
    if (isRetired) return invalid(NOT_CURRENT, successor);
  }
  return { valid: true, successor: null, error: null, fetchedAt, reason: null };
}

async function remoteLookup(
  resolver: Resolver,
  spec: SourceSpec,
  id: string,
  species: string | null,
  onError: "raise" | "indeterminate",
  refresh: boolean,
): Promise<Lookup> {
  const url = resolver.url(spec, id);
  const cachePath = cachePathFor(resolver, spec, id);

  if (!refresh && cachePath !== null) {
    const hit = readRemoteCache(cachePath);
    if (hit !== null) {
      try {
        return verdictFrom(
          resolver,
          spec,
          id,
          species,
          hit.status,
          hit.body,
          hit.fetchedAt,
        );
      } catch (e) {
        // An entry this version cannot read (written by an older one) is
        // ignored and refetched, like a corrupt file.
        if (!(e instanceof RemoteError)) throw e;
      }
    }
  }

  try {
    const res = await send(url, resolver.body ? resolver.body(spec, id) : null);
    const fetchedAt = utcStamp();
    // exists() runs before the write, so a response with no answer is never cached.
    const lookup = verdictFrom(
      resolver,
      spec,
      id,
      species,
      res.status,
      res.body,
      fetchedAt,
    );
    if (cachePath !== null) {
      const kept = resolver.cacheBody(res.status, res.body);
      writeRemoteCache(cachePath, url, res.status, kept, fetchedAt);
    }
    return lookup;
  } catch (e) {
    if (e instanceof RemoteError && onError === "indeterminate") {
      return {
        valid: false,
        successor: null,
        error: e.message,
        fetchedAt: null,
        reason: null,
      };
    }
    throw e;
  }
}

/** The verdict for one input item. fetchedAt is the stamp of the response used. */
export interface RemoteVerdict {
  valid: boolean | null;
  normalized: string | null;
  suggestion: string | null;
  suggestionKind: SuggestionKind | null;
  reason: Reason | null;
  error: string | null;
  fetchedAt: string | null;
}

/**
 * How to answer one input. "id" is a well-formed input with no surrounding
 * whitespace, "repair" an input whose format repair is looked up, and "none" an
 * input with no repair. `form` is the normalized form (for "id") or the repair
 * candidate (for "repair"); `lookup` is its base id, which the resolver checks.
 * `reason` is the shape reason of an input that is not well formed as given.
 */
type Plan =
  | { kind: "missing" }
  | { kind: "none"; reason: Reason }
  | { kind: "id"; lookup: string; form: string }
  | { kind: "repair"; lookup: string; form: string; reason: Reason };

function planFor(spec: SourceSpec, item: string): Plan {
  const trimmed = trim(item);
  const canonical = canonicalForm(spec, trimmed);
  if (trimmed === item && canonical !== null) {
    return { kind: "id", lookup: baseId(spec, canonical), form: canonical };
  }
  const reason = malformedReason(spec, item);
  const candidate = canonical ?? suggest(spec, trimmed);
  if (candidate === null) return { kind: "none", reason };
  return { kind: "repair", lookup: baseId(spec, candidate), form: candidate, reason };
}

/**
 * Concurrent remote lookups, from BIOBOUNCER_REMOTE_WORKERS (default 1, the same
 * default as Python). One means sequential, which keeps the conformance corpus
 * deterministic. A value that is not a whole number counts as 1.
 */
export function remoteWorkers(): number {
  const raw = env("BIOBOUNCER_REMOTE_WORKERS");
  if (!raw || !/^\s*[+-]?[0-9]+\s*$/.test(raw)) return 1;
  return Math.max(1, Number.parseInt(raw.trim(), 10));
}

/**
 * Resolve each id. Sequential by default; with BIOBOUNCER_REMOTE_WORKERS above
 * one, up to that many lookups are in flight at once. Per-host spacing still
 * applies through the default transport. Each id writes its own cache file, and
 * the result is keyed by id, so concurrency never changes a verdict. When a
 * lookup throws, no new lookup starts, the ones in flight finish, and the first
 * error is thrown.
 */
async function resolveIds(
  ids: string[],
  lookup: (id: string) => Promise<Lookup>,
): Promise<Map<string, Lookup>> {
  const resolved = new Map<string, Lookup>();
  const workers = Math.min(remoteWorkers(), ids.length);
  if (workers <= 1) {
    for (const id of ids) resolved.set(id, await lookup(id));
    return resolved;
  }
  const state: { next: number; failure: { error: unknown } | null } = {
    next: 0,
    failure: null,
  };
  const work = async (): Promise<void> => {
    while (state.failure === null && state.next < ids.length) {
      const id = ids[state.next++] as string;
      try {
        resolved.set(id, await lookup(id));
      } catch (e) {
        state.failure ??= { error: e };
      }
    }
  };
  await Promise.all(Array.from({ length: workers }, work));
  if (state.failure !== null) throw state.failure.error;
  return resolved;
}

/**
 * Look up a batch of already-coerced items against a source's remote resolver.
 *
 * A well-formed input is looked up by its base id; one that exists is valid with
 * its normalized form, and one that exists but is retired is invalid with its
 * successor as the suggestion. An input with surrounding whitespace, or one that
 * fails the pattern, is invalid; its format repair (the trimmed value, or the
 * case, padding, or CURIE fix) is looked up, and when the repair exists it is the
 * suggestion (kind "format"), or when it is retired its successor is. A repair
 * whose lookup fails stays invalid with no suggestion. `species` is a canonical
 * name, or null.
 *
 * The reason of an input with whitespace, or one that fails the pattern, is
 * "wrong_prefix" or "malformed" whatever its repair's lookup gives. A
 * well-formed input takes the reason of its own lookup (see verdictFrom),
 * except that a successor of kind "format" (a genenames case answer) makes it
 * "malformed".
 */
export async function remoteVerdicts(
  spec: SourceSpec,
  items: Array<string | null>,
  species: string | null,
  onError: "raise" | "indeterminate",
  refresh = false,
): Promise<RemoteVerdict[]> {
  const resolver = getResolver(spec);

  const plans: Plan[] = [];
  const need = new Set<string>();
  for (const item of items) {
    const plan: Plan = item === null ? { kind: "missing" } : planFor(spec, item);
    plans.push(plan);
    if (plan.kind === "id" || plan.kind === "repair") need.add(plan.lookup);
  }

  const resolved = await resolveIds([...need].sort(), (id) =>
    remoteLookup(resolver, spec, id, species, onError, refresh),
  );

  const kindOf = (lookup: string, successor: string): SuggestionKind =>
    resolver.successorKind ? resolver.successorKind(lookup, successor) : REPLACED;

  return plans.map((plan): RemoteVerdict => {
    const out: RemoteVerdict = {
      valid: false,
      normalized: null,
      suggestion: null,
      suggestionKind: null,
      reason: null,
      error: null,
      fetchedAt: null,
    };
    if (plan.kind === "missing") return { ...out, valid: null };
    if (plan.kind === "none") return { ...out, reason: plan.reason };
    const r = resolved.get(plan.lookup);
    const fetchedAt = r?.fetchedAt ?? null;
    const successor = r?.successor || null;
    const successorKind = successor !== null ? kindOf(plan.lookup, successor) : null;
    if (plan.kind === "id") {
      // The id's own lookup could not be determined.
      if (r && r.error !== null)
        return { ...out, valid: null, error: r.error, fetchedAt };
      if (r?.valid) return { ...out, valid: true, normalized: plan.form, fetchedAt };
      // A successor that only fixes the case (genenames) means a malformed input.
      const reason = successorKind === FORMAT ? MALFORMED : (r?.reason ?? NOT_FOUND);
      return {
        ...out,
        suggestion: successor,
        suggestionKind: successorKind,
        reason,
        fetchedAt,
      };
    }
    // A malformed input is invalid regardless, and keeps its shape reason. Its
    // repair is suggested when it exists, or its successor when the repair is
    // retired; a failed lookup leaves it invalid with no suggestion.
    const reason = plan.reason;
    if (r && r.error === null && r.valid) {
      return {
        ...out,
        suggestion: plan.form,
        suggestionKind: FORMAT,
        reason,
        fetchedAt,
      };
    }
    if (r && r.error === null && successor !== null) {
      return {
        ...out,
        suggestion: successor,
        suggestionKind: successorKind,
        reason,
        fetchedAt,
      };
    }
    return { ...out, reason, fetchedAt };
  });
}
