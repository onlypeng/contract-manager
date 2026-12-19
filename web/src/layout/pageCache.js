import { defineComponent, h, markRaw, ref } from "vue";

// Route components are lazy `() => import(...)` loaders until the router has
// navigated to them. A layered tab can display an owner main page whose route
// was never navigated to (e.g. refreshing a sub-page such as /contracts/new):
// handing the raw loader to <component :is> makes Vue call it as a functional
// component and render "[object Promise]". Resolve such loaders here, cache the
// real component and bump a reactive version so the layer re-renders once ready.
const resolvedRouteComponents = new Map();
const loadingRecords = new Set();
export const routeViewVersion = ref(0);

function isLazyRouteComponent(value) {
  return (
    typeof value === "function"
    && !value.setup
    && !value.render
    && !value.__vccOpts
    && !value.__asyncLoader
  );
}

function routePropsFor(record, route) {
  const option = record?.props?.default;
  if (!option) return {};
  if (option === true) return route.params || {};
  if (typeof option === "function") return option(route) || {};
  return option;
}

/** Resolve the leaf record's component for a layer, loading lazy chunks on demand. */
export function resolveLayerView(route) {
  if (!route?.matched?.length) return null;
  const record = route.matched[route.matched.length - 1];
  const raw = record?.components?.default;
  if (!raw) return null;
  const props = routePropsFor(record, route);
  if (!isLazyRouteComponent(raw)) return { component: raw, props };
  if (resolvedRouteComponents.has(record)) {
    return { component: resolvedRouteComponents.get(record), props };
  }
  if (!loadingRecords.has(record)) {
    loadingRecords.add(record);
    Promise.resolve()
      .then(() => raw())
      .then((module) => {
        const component = module?.default || module;
        if (component) {
          resolvedRouteComponents.set(record, component);
          routeViewVersion.value += 1;
        }
      })
      .catch(() => {
        loadingRecords.delete(record);
      });
  }
  return null;
}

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
