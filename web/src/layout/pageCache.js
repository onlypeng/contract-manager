import { defineComponent, h, markRaw } from "vue";

/**
 * Named KeepAlive shell per cache key.
 *
 * Vue's `<keep-alive :include="...">` matches the *component name*, while this
 * app caches one instance per tab layer (main page + sub-page). Each cache
 * key therefore gets a tiny shell component whose name is the cache key and
 * which simply renders the resolved route component. The key is stable for as
 * long as the layer lives, so the shell (and cached instance) stay stable;
 * once the key leaves `cachedViews`, KeepAlive prunes the entry and
 * `pruneShells` drops the shell from the registry.
 */
const shells = new Map();

export function cachedShell(key, Component) {
  if (!key || !Component) return Component;
  const existing = shells.get(key);
  if (existing) return existing;
  const target = Component;
  const shell = markRaw(
    defineComponent({
      name: key,
      setup(_, { attrs, slots }) {
        return () => h(target, { ...attrs }, slots);
      },
    })
  );
  shells.set(key, shell);
  return shell;
}

export function pruneShells(keys) {
  const alive = new Set(keys);
  for (const key of [...shells.keys()]) {
    if (!alive.has(key)) shells.delete(key);
  }
}
