/** Shared group/tag matching for counterparties and contract templates.

A record with no group is treated as universal unless strictGroup is on;
when tags are selected, a record must carry at least one of them (OR).
Keep in sync with ``app/master_links.py:link_filter`` on the server.
 */

function asList(value) {
  if (value == null || value === "") return [];
  const raw = Array.isArray(value) ? value : [value];
  const out = [];
  for (const item of raw) {
    const text = String(item || "").trim();
    if (text && !out.includes(text)) out.push(text);
  }
  return out;
}

export function matchMasterLinks(item, groupName, tags, options = {}) {
  const { strictGroup = false } = options;
  const group = String(groupName || "").trim();
  const itemGroup = String(item?.group_name || item?.group || "").trim();
  if (group) {
    if (itemGroup !== group && (strictGroup || itemGroup !== "")) return false;
  }
  const wanted = asList(tags);
  if (wanted.length) {
    const actual = asList(item?.tags);
    if (!wanted.some((tag) => actual.includes(tag))) return false;
  }
  return true;
}

/** Filter master rows while always keeping the currently selected values. */
export function filterMasterItems(items, groupName, tags, options = {}) {
  const { keepValues = [], keepIds = [], strictGroup = false } = options;
  const keep = new Set(keepValues.map((v) => String(v || "")));
  const keepId = new Set(keepIds.map((v) => String(v || "")));
  return (items || []).filter((item) =>
    keep.has(String(item?.name ?? item?.id ?? ""))
    || keepId.has(String(item?.id ?? ""))
    || matchMasterLinks(item, groupName, tags, { strictGroup })
  );
}
