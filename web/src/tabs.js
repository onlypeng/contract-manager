import { reactive } from "vue";

/**
 * Multi-instance page tabs ("多开页签").
 *
 * Each distinct route path gets its own tab so several pages — including
 * multiple contract detail pages — can stay open at once. Tabs are kept in
 * sessionStorage so a browser refresh restores the workspace. The dashboard
 * tab is pinned and can never be closed.
 */
const STORAGE_KEY = "cm_open_tabs";
const HOME = { key: "/", path: "/", fullPath: "/", title: "工作台", pinned: true };

// Only pages reachable from the sidebar navigation become tabs. Sub-pages such
// as contract editors, contract details and flow design are opened "inside"
// the current tab and never add one of their own.
const NAV_PATHS = new Set([
  "/",
  "/contracts",
  "/approvals",
  "/groups",
  "/groups/summary",
  "/tags",
  "/counterparties",
  "/templates",
  "/admin/users",
  "/admin/departments",
  "/admin/positions",
  "/admin/flows",
  "/admin/company",
  "/admin/dictionaries",
  "/admin/email-settings",
  "/admin/logs",
  "/admin/upgrade",
]);

export function isNavPath(path) {
  return NAV_PATHS.has(path);
}

/** Map a sub-page to the nav tab that owns it (used for active highlight). */
export function tabOwnerPath(path) {
  if (NAV_PATHS.has(path)) return path;
  if (path.startsWith("/contracts/") || path.startsWith("/signed-contracts")) return "/contracts";
  if (path.startsWith("/admin/flows/")) return "/admin/flows";
  if (path.startsWith("/templates/")) return "/templates";
  if (path.startsWith("/groups/")) return "/groups";
  return "";
}

const state = reactive({ tabs: [{ ...HOME }] });
let restored = false;

function restore() {
  if (restored) return;
  restored = true;
  if (typeof window === "undefined") return;
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (!Array.isArray(saved)) return;
    const list = saved
      .filter(
        (item) =>
          item &&
          typeof item.key === "string" &&
          typeof item.path === "string" &&
          isNavPath(item.path)
      )
      .map((item) => ({
        key: item.key,
        path: item.path,
        fullPath: item.fullPath || item.path,
        title: item.title || item.path,
        pinned: item.key === "/",
      }));
    if (!list.some((item) => item.key === "/")) list.unshift({ ...HOME });
    state.tabs.splice(0, state.tabs.length, ...list);
  } catch (error) {
    // Storage is best-effort only.
  }
}

function persist() {
  if (typeof window === "undefined") return;
  try {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify(
        state.tabs.map((tab) => ({
          key: tab.key,
          path: tab.path,
          fullPath: tab.fullPath,
          title: tab.title,
          pinned: tab.pinned,
        }))
      )
    );
  } catch (error) {
    // Ignore quota / privacy mode failures.
  }
}

restore();

/** Record the current route as an open tab (or update its stored fullPath). */
export function openTab(route) {
  if (!route || !route.path) return;
  if (!isNavPath(route.path)) return;
  const key = route.path;
  const title = route.meta?.title || key;
  const fullPath = route.fullPath || route.path;
  const existing = state.tabs.find((tab) => tab.key === key);
  if (existing) {
    existing.fullPath = fullPath;
  } else {
    state.tabs.push({
      key,
      path: route.path,
      fullPath,
      title,
      pinned: key === "/",
    });
  }
  persist();
}

/** Override a tab label with a meaningful dynamic title (contract no, etc.). */
export function setTabTitle(path, title) {
  if (!path || !title) return;
  const tab = state.tabs.find((item) => item.key === path);
  if (tab && tab.title !== title) {
    tab.title = title;
    persist();
  }
}

/** Remove a tab. Returns the tab that should become active, if any. */
export function closeTab(key) {
  const index = state.tabs.findIndex((tab) => tab.key === key);
  if (index < 0 || state.tabs[index].pinned) return null;
  state.tabs.splice(index, 1);
  persist();
  return state.tabs[Math.min(index, state.tabs.length - 1)] || state.tabs[0] || null;
}

/** Close every closable tab to the left of ``key``. */
export function closeLeftTabs(key) {
  const index = state.tabs.findIndex((tab) => tab.key === key);
  if (index < 0) return { removed: [], target: null };
  const removed = [];
  const kept = state.tabs.filter((tab, i) => {
    if (i < index && !tab.pinned) {
      removed.push(tab.key);
      return false;
    }
    return true;
  });
  if (removed.length) {
    state.tabs.splice(0, state.tabs.length, ...kept);
    persist();
  }
  return {
    removed,
    target: state.tabs.find((tab) => tab.key === key) || state.tabs[0] || null,
  };
}

/** Close every closable tab to the right of ``key``. */
export function closeRightTabs(key) {
  const index = state.tabs.findIndex((tab) => tab.key === key);
  if (index < 0) return { removed: [], target: null };
  const removed = [];
  const kept = state.tabs.filter((tab, i) => {
    if (i > index && !tab.pinned) {
      removed.push(tab.key);
      return false;
    }
    return true;
  });
  if (removed.length) {
    state.tabs.splice(0, state.tabs.length, ...kept);
    persist();
  }
  return {
    removed,
    target: state.tabs.find((tab) => tab.key === key) || state.tabs[0] || null,
  };
}

/** Keep only the pinned tab and the given tab. */
export function closeOtherTabs(key) {
  const keep = state.tabs.filter((tab) => tab.pinned || tab.key === key);
  const list = keep.length ? keep : [{ ...HOME }];
  state.tabs.splice(0, state.tabs.length, ...list);
  persist();
  return state.tabs.find((tab) => tab.key === key) || state.tabs[0];
}

/** Close every tab except the pinned home tab. */
export function closeAllTabs() {
  const home = state.tabs.find((tab) => tab.pinned) || { ...HOME };
  state.tabs.splice(0, state.tabs.length, home);
  persist();
  return home;
}

export function useTabs() {
  return { tabs: state.tabs };
}
