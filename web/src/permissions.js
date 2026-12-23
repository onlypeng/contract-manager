import { computed, effectScope, watchEffect } from "vue";
import { session } from "./api";

/** Permission helpers backed by the resolved `permissions.keys` from bootstrap.
 *
 * The backend still ships legacy `can_*` / `menus.*` aliases for backwards
 * compatibility, but the SPA consumes the permission keys directly so the
 * button visibility key and the backend decorator key are the same string.
 */
export function currentPermissionKeys() {
  return new Set(session.meta?.permissions?.keys || []);
}

export function hasPermission(key) {
  if (!key) return false;
  return currentPermissionKeys().has(key);
}

export function usePermissions() {
  const keys = computed(() => new Set(session.meta?.permissions?.keys || []));
  const can = (key) => keys.value.has(key);
  const canAny = (...wanted) => wanted.some((key) => keys.value.has(key));
  const canAll = (...wanted) => wanted.every((key) => keys.value.has(key));
  const dataScope = computed(() => session.meta?.permissions?.data_scope || "self");
  const dataScopeLabel = computed(
    () => session.meta?.permissions?.data_scope_label || ""
  );
  return { keys, can, canAny, canAll, dataScope, dataScopeLabel };
}

function evaluatePerm(value, all) {
  const wanted = (Array.isArray(value) ? value : [value]).filter(Boolean);
  if (!wanted.length) return false;
  return all
    ? wanted.every((key) => hasPermission(key))
    : wanted.some((key) => hasPermission(key));
}

/** `v-perm="'contract_create'"` / `v-perm:all="['a', 'b']"`.
 *
 * Hidden (display: none) rather than removed so the element can come back if
 * the reactive permission keys change after a bootstrap refresh.
 */
const directiveState = new WeakMap();

export const permDirective = {
  mounted(el, binding) {
    const state = { binding };
    directiveState.set(el, state);
    const scope = effectScope();
    el.__permScope = scope;
    scope.run(() => {
      watchEffect(() => {
        const current = state.binding || binding;
        const allowed = evaluatePerm(current.value, current.arg === "all");
        el.style.display = allowed ? "" : "none";
        el.setAttribute("aria-hidden", allowed ? "false" : "true");
      });
    });
  },
  updated(el, binding) {
    const state = directiveState.get(el);
    if (state) state.binding = binding;
  },
  unmounted(el) {
    el.__permScope?.stop();
    el.__permScope = null;
    directiveState.delete(el);
  },
};
