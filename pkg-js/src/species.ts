// Read the species option against a source's species map, ported from
// pkg-py/src/biobouncer/_species.py.

import { UnknownSpeciesError } from "./errors";
import { emitWarning } from "./io";
import type { SourceSpec, SpeciesEntry } from "./registry";

/** The warning type for a species given to a source that does not check species. */
export const SPECIES_IGNORED_WARNING = "SpeciesIgnoredWarning";

/** A species value as the error text shows it: a string in single quotes. */
function describe(value: unknown): string {
  return typeof value === "string" ? `'${value}'` : String(value);
}

function accepted(map: readonly SpeciesEntry[]): string {
  return map
    .map((e) => `${String(e.name)} (${String(e.common)}, taxon ${String(e.taxon)})`)
    .join(", ");
}

function taxonEntry(map: readonly SpeciesEntry[], taxon: number): SpeciesEntry | null {
  return map.find((e) => e.taxon === taxon) ?? null;
}

function nameEntry(map: readonly SpeciesEntry[], name: string): SpeciesEntry | null {
  const folded = name.toLowerCase();
  return (
    map.find((e) =>
      [e.name, e.common].some(
        (n) => typeof n === "string" && n.toLowerCase() === folded,
      ),
    ) ?? null
  );
}

/**
 * The canonical species name for `species`, or null when there is none.
 *
 * A source with a species map accepts the map's `name` or `common` name in any
 * case, or a taxon id as an integer or a string of ASCII digits. Any other value
 * throws UnknownSpeciesError, which lists what the source accepts.
 *
 * A source without a species map does not check species: a given species is
 * dropped (null) and one SpeciesIgnoredWarning is emitted for the call.
 */
export function resolveSpecies(spec: SourceSpec, species: unknown): string | null {
  if (species === null || species === undefined) return null;
  const block = spec.species;
  if (!block) {
    emitWarning(
      `The species argument is ignored for '${spec.key}', which does not check species.`,
      SPECIES_IGNORED_WARNING,
    );
    return null;
  }
  const map = block.map ?? [];
  let entry: SpeciesEntry | null = null;
  if (typeof species === "number" && Number.isInteger(species)) {
    entry = taxonEntry(map, species);
  } else if (typeof species === "bigint") {
    entry = taxonEntry(map, Number(species));
  } else if (typeof species === "string") {
    entry = /^[0-9]+$/.test(species)
      ? taxonEntry(map, Number(species))
      : nameEntry(map, species);
  }
  if (entry === null || typeof entry.name !== "string") {
    throw new UnknownSpeciesError(
      `Unknown species ${describe(species)} for '${spec.key}'. Use one of: ${accepted(map)}.`,
    );
  }
  return entry.name;
}
