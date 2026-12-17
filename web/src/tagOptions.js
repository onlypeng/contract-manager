/** Shared helpers for contract tag selectors.

A contract's tags must follow its selected group: tags belonging to another
group are hidden, while ungrouped tags stay available for every contract.
 */

export function tagGroupOptions(options, groupName) {
  const selected = String(groupName || "").trim();
  const list = selected
    ? (options || []).filter(
        (item) => !String(item.group || "").trim()
          || String(item.group).trim() === selected
      )
    : (options || []);

  const map = new Map();
  for (const item of list) {
    const name = String(item.group || "").trim();
    if (!map.has(name)) map.set(name, []);
    map.get(name).push(item);
  }
  return [...map.entries()]
    .sort((a, b) => (a[0] === "" ? 1 : 0) - (b[0] === "" ? 1 : 0) || a[0].localeCompare(b[0], "zh"))
    .map(([name, tags]) => ({ name, tags }));
}

/** Keep only tags still valid after the contract group changes. */
export function pruneTagsForGroup(tags, options, groupName) {
  const selected = String(groupName || "").trim();
  if (!selected) return tags;
  const allowed = new Set(
    (options || [])
      .filter((item) => !String(item.group || "").trim() || String(item.group).trim() === selected)
      .map((item) => item.value)
  );
  return (tags || []).filter((tag) => allowed.has(tag));
}
