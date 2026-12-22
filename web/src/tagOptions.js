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

/** Processing-fee item dropdown: only tags already ticked on the contract.
 *
 * The item name of a fee row comes from a contract tag. Since tags are
 * themselves pruned by the selected group (pruneTagsForGroup), restricting to
 * the contract's chosen tags also honours the group limit. A row's currently
 * referenced value is always kept so editing an old contract never loses a
 * fee item whose tag was later unticked/removed.
 */
export function feeItemOptions(tagOptions, formTags, feeItems) {
  const selected = new Set((formTags || []).map((v) => String(v)));
  const kept = new Set((feeItems || []).map((r) => String(r.item_name || "")));
  return (tagOptions || []).filter((opt) => {
    const value = String(opt.value || opt.label);
    return selected.has(value) || kept.has(value);
  });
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
