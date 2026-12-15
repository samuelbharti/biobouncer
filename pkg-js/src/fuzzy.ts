// Fuzzy "did you mean" for cache mode, ported from pkg-py/src/biobouncer/_fuzzy.py.
// Bounded unit-cost Levenshtein (insert/delete/substitute = 1, no transposition),
// nearest candidate within k, ties broken by the code-point-smallest candidate in
// the snapshot's own spelling. Lengths and edits count Unicode code points, as
// Python's len() does, not UTF-16 code units.

/** One candidate: its own spelling and the code points the distance is measured on. */
export interface FuzzyEntry {
  id: string;
  target: Int32Array;
}

/** Candidate ids bucketed by code-point length, for length-based pruning. */
export type FuzzyIndex = Map<number, FuzzyEntry[]>;

/** The code points of `s`. */
export function codePoints(s: string): Int32Array {
  const out: number[] = [];
  for (const ch of s) out.push(ch.codePointAt(0) ?? 0);
  return Int32Array.from(out);
}

/** Compare two strings by Unicode code point, as Python and R compare strings. */
export function compareCodePoints(a: string, b: string): number {
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const ca = a.codePointAt(i) ?? 0;
    const cb = b.codePointAt(i) ?? 0;
    if (ca !== cb) return ca < cb ? -1 : 1;
    if (ca > 0xffff) i++;
  }
  return a.length === b.length ? 0 : a.length < b.length ? -1 : 1;
}

/**
 * Bucket `ids` by code-point length. With `ignoreCase`, each candidate is
 * measured in lowercase; the bucket still uses the length of its own spelling.
 */
export function fuzzyIndex(ids: Iterable<string>, ignoreCase = false): FuzzyIndex {
  const buckets: FuzzyIndex = new Map();
  for (const id of ids) {
    const own = codePoints(id);
    const entry = { id, target: ignoreCase ? codePoints(id.toLowerCase()) : own };
    const arr = buckets.get(own.length);
    if (arr) arr.push(entry);
    else buckets.set(own.length, [entry]);
  }
  return buckets;
}

// Two rows reused across calls, so a search over thousands of candidates does
// not allocate two arrays per candidate.
let rowA = new Int32Array(64);
let rowB = new Int32Array(64);

/** Edit distance between code-point arrays `a` and `b`, or null when it exceeds `k`. */
export function boundedLevenshtein(
  a: ArrayLike<number>,
  b: ArrayLike<number>,
  k: number,
): number | null {
  const la = a.length;
  const lb = b.length;
  if (Math.abs(la - lb) > k) return null;
  if (rowA.length < lb + 1) {
    rowA = new Int32Array(lb + 1);
    rowB = new Int32Array(lb + 1);
  }
  let prev = rowA;
  let cur = rowB;
  for (let j = 0; j <= lb; j++) prev[j] = j;

  for (let i = 1; i <= la; i++) {
    cur[0] = i;
    let rowMin = i;
    const ai = a[i - 1];
    for (let j = 1; j <= lb; j++) {
      // j is in [1, lb] and both rows hold at least lb + 1 cells, so every read
      // is in bounds; the ?? 0 only satisfies noUncheckedIndexedAccess.
      const up = prev[j] ?? 0;
      const left = cur[j - 1] ?? 0;
      const diag = prev[j - 1] ?? 0;
      const cost = ai === b[j - 1] ? 0 : 1;
      const v = Math.min(up + 1, left + 1, diag + cost);
      cur[j] = v;
      if (v < rowMin) rowMin = v;
    }
    if (rowMin > k) return null;
    const swap = prev;
    prev = cur;
    cur = swap;
  }

  const d = prev[lb] ?? 0;
  return d <= k ? d : null;
}

/**
 * The nearest candidate to `s` within `maxDistance`, or null. The index decides
 * whether case counts: one built with `ignoreCase` measures lowercased forms, but
 * the candidate is returned and tie-broken in its original spelling.
 */
export function fuzzySuggest(
  s: string,
  index: FuzzyIndex,
  maxDistance: number,
  ignoreCase = false,
): string | null {
  let best: string | null = null;
  let bestDistance = maxDistance + 1;
  const probe = codePoints(ignoreCase ? s.toLowerCase() : s);
  const length = codePoints(s).length;

  for (let candLen = length - maxDistance; candLen <= length + maxDistance; candLen++) {
    const bucket = index.get(candLen);
    if (!bucket) continue;
    for (const cand of bucket) {
      // A candidate farther than the best so far cannot win, so the bound
      // shrinks as better candidates turn up. Ties at the best distance still
      // pass, for the tie-break.
      const d = boundedLevenshtein(
        probe,
        cand.target,
        Math.min(maxDistance, bestDistance),
      );
      if (d === null) continue;
      if (
        d < bestDistance ||
        (d === bestDistance && (best === null || compareCodePoints(cand.id, best) < 0))
      ) {
        bestDistance = d;
        best = cand.id;
      }
    }
  }
  return best;
}
