/* OLD GROUP NAMES -> NEW, for what the Functions store (2026-12-15).
 *
 * An alert subscription keeps its sector as free text in KV, and a saved role
 * keeps a copy of its sector and category, in KV and in D1. The repo cannot
 * rewrite either, so a sector or sub-sector renamed in data/schema.json is
 * read through its `renamed` map (scripts/group_names.py) wherever one of
 * those copies is handed back: the alert's settings page then shows the
 * group the alert matches now (scripts/digest.py reads it the same way)
 * instead of "Any sector", and a saved role names the group it sits in.
 *
 * A Pages Function cannot read a repo file at runtime, so the map is RESTATED
 * here between the markers, as JSON, the way functions/_brand.js restates
 * brand.json. scripts/rename_group.py writes it with schema.json, and
 * selftest (check_old_group_names_open_what_they_became) fails while the two
 * differ. Empty until a group is renamed, and an empty map changes nothing.
 */
export const RENAMED = /* RENAMED */{}/* /RENAMED */;

const SEP = " / ";
const own = (m, k) => Object.prototype.hasOwnProperty.call(m, k) && typeof m[k] === "string";
const cut = (t) => { const i = t.indexOf(SEP); return i < 0 ? [t, null] : [t.slice(0, i), t.slice(i + SEP.length)]; };

/* [sector, category] under the names they carry now. ONE lookup: the map
 * has no chains (group_names.problems refuses one). A split or removed
 * category became its whole sector, and comes back with no category. */
export function renamePair(sector, category, map = RENAMED) {
  if (typeof sector !== "string" || !sector) return [sector, category];
  if (typeof category === "string" && category && own(map, sector + SEP + category)) {
    return cut(map[sector + SEP + category]);
  }
  if (own(map, sector)) return [cut(map[sector])[0], category];
  return [sector, category];
}

/* An alert's stored sector, as it is called now. */
export function renameSector(sector, map = RENAMED) {
  return renamePair(sector, null, map)[0];
}
