import { reactive } from "vue";

/**
 * Tags view store — modelled on RuoYi-Vue3's `store/modules/tagsView`
 * (visitedViews / cachedViews plus add / delete / refresh actions), adapted to
 * this application's layered page model:
 *
 * - `visitedViews` are the open module tabs (one per sidebar page; the home
 *   tab is pinned). Tabs persist in sessionStorage across browser refreshes.
 * - Every tab owns a main (list) page and may additionally show one sub-page
 *   (contract detail / editor / flow designer …) above it.
 * - `cachedViews` holds the KeepAlive cache names (one per tab layer, derived
 *   from tab context id + page path + refresh version). AppMain binds
 *   `<keep-alive :include="cachedViews">`, so open tabs and their sub-pages
 *   stay mounted and are pruned as soon as a tab is closed or refreshed.
 */
const STORAGE_KEY = "cm_open_tabs";
const HOME = { key: "/", path: "/", fullPath: "/", title: "工作台", pinned: true };

// Only pages reachable from the sidebar navigation become tabs. Sub-pages open
// inside the tab that owns them and never spawn a tab of their own.
const NAV_PATHS = new Set([
  "/",
  "/contracts",
  "/approvals",
  "/groups",
  "/groups/summary",
  "/tags",
  "/tags/summary",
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

// Tab labels are the navigation menu names and never follow page content
// (e.g. opening a contract detail keeps the tab labelled 合同台账).
const NAV_TITLES = {
  "/": "工作台",
  "/contracts": "合同台账",
  "/approvals": "待办审批",
  "/groups": "分组维护",
  "/groups/summary": "分组汇总",
  "/tags": "标签管理",
  "/tags/summary": "标签视图",
  "/counterparties": "相对方管理",
  "/templates": "模板管理",
  "/admin/users": "用户管理",
  "/admin/departments": "部门管理",
  "/admin/positions": "职位管理",
  "/admin/flows": "审批流程",
  "/admin/company": "公司信息",
  "/admin/dictionaries": "数据字典",
  "/admin/email-settings": "邮件设置",
  "/admin/logs": "操作日志",
  "/admin/upgrade": "系统升级",
};

export function navTitle(path) {
  return NAV_TITLES[path] || "";
}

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

/** "sub" pages are declared in router meta; path heuristics are the fallback. */
export function pageLayer(route) {
  if (!route?.path) return "main";
  if (route.meta?.layer) return route.meta.layer === "sub" ? "sub" : "main";
  return !isNavPath(route.path) && !!tabOwnerPath(route.path) ? "sub" : "main";
}

/** Key of the tab/page context that owns this route. */
export function pageOwnerKey(route) {
  if (!route?.path) return "/";
  return route.meta?.owner || tabOwnerPath(route.path) || route.path;
}

/** Tab key of the route currently shown (empty for tab-less pages). */
export function activeTabKeyFor(route) {
  if (!route?.path) return "";
  const owner = pageOwnerKey(route);
  if (owner && isNavPath(owner)) return owner;
  const fallback = tabOwnerPath(route.path);
  return fallback && isNavPath(fallback) ? fallback : "";
}

function snapshot(route) {
  return {
    path: route.path,
    fullPath: route.fullPath || route.path,
    title: route.meta?.title || "",
  };
}

const state = reactive({
  visitedViews: [{ ...HOME }],
  cachedViews: [],
  // Per-tab layered page context: { id, main, sub, mainVersion, subVersion }.
  contexts: {},
});

let contextSeq = 0;
let lastOwnerKey = "";
let restored = false;

function contextFor(key) {
  const id = key || "/";
  if (!state.contexts[id]) {
    state.contexts[id] = {
      id: ++contextSeq,
      main: null,
      sub: null,
      mainVersion: 0,
      subVersion: 0,
    };
  }
  return state.contexts[id];
}

export function pageContext(key) {
  return contextFor(key);
}

function cacheKeyFor(ctx, layer) {
  if (!ctx) return "";
  if (layer === "main") {
    return ctx.main ? `${ctx.id}:main:${ctx.main.path}#${ctx.mainVersion}` : "";
  }
  return ctx.sub ? `${ctx.id}:sub:${ctx.sub.fullPath}#${ctx.subVersion}` : "";
}

/** KeepAlive cache name of a tab layer (read-only, never creates a context). */
export function viewCacheKey(key, layer) {
  return cacheKeyFor(state.contexts[key], layer);
}

// ---- Persistence of the open tabs -----------------------------------------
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
        title: NAV_TITLES[item.path] || item.title || item.path,
        pinned: item.key === "/",
      }));
    if (!list.some((item) => item.key === "/")) list.unshift({ ...HOME });
    state.visitedViews.splice(0, state.visitedViews.length, ...list);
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
        state.visitedViews.map((tab) => ({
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

// ---- Cached views (KeepAlive include list) --------------------------------
export function addCachedView(key) {
  if (!key) return;
  if (!state.cachedViews.includes(key)) state.cachedViews.push(key);
}

export function delCachedView(key) {
  if (!key) return;
  const index = state.cachedViews.indexOf(key);
  if (index > -1) state.cachedViews.splice(index, 1);
}

// ---- Visited views (open tabs) --------------------------------------------
export function addVisitedView(route, ownerRoute = null) {
  if (!route?.path || route.path === "/login") return;
  let target = route;
  if (!isNavPath(route.path)) {
    const owner = pageOwnerKey(route);
    if (!owner || !isNavPath(owner)) return;
    // Sub-pages never spawn their own tab; open the owning tab when it is not
    // in the list yet (direct URL / restored workspace edge case).
    if (state.visitedViews.some((tab) => tab.key === owner)) return;
    if (!ownerRoute || !ownerRoute.path) return;
    target = ownerRoute;
  }
  const key = target.path;
  const title = NAV_TITLES[key] || target.meta?.title || key;
  const fullPath = target.fullPath || target.path;
  const existing = state.visitedViews.find((tab) => tab.key === key);
  if (existing) {
    existing.fullPath = fullPath;
    existing.title = title;
  } else {
    state.visitedViews.push({
      key,
      path: key,
      fullPath,
      title,
      pinned: key === "/",
    });
  }
  persist();
}

/** Remember which main/sub page each tab is currently showing. */
export function recordPageRoute(route) {
  if (!route?.path) return;
  const ownerKey = pageOwnerKey(route);
  // Drop cached instances of tab-less pages (通知中心, 修改密码 …) once the
  // user navigates to another page context so they do not linger in KeepAlive.
  if (
    lastOwnerKey &&
    lastOwnerKey !== ownerKey &&
    !state.visitedViews.some((tab) => tab.key === lastOwnerKey)
  ) {
    dropPageContext(lastOwnerKey);
  }
  lastOwnerKey = ownerKey;

  const ctx = contextFor(ownerKey);
  if (pageLayer(route) === "sub" && isNavPath(ownerKey)) {
    if (!ctx.main) {
      ctx.main = { path: ownerKey, fullPath: ownerKey, title: "" };
      addCachedView(cacheKeyFor(ctx, "main"));
    }
    const next = snapshot(route);
    // Returning to the same sub-page of the same tab (e.g. switching tabs and
    // clicking this tab again) keeps the cached instance; navigating to a
    // different sub-page (detail -> edit) creates a fresh instance.
    const sameSub = Boolean(ctx.sub && ctx.sub.fullPath === next.fullPath);
    if (!sameSub) {
      const oldKey = cacheKeyFor(ctx, "sub");
      if (oldKey) delCachedView(oldKey);
      ctx.sub = next;
      ctx.subVersion += 1;
      addCachedView(cacheKeyFor(ctx, "sub"));
    } else {
      ctx.sub = next;
    }
    return;
  }

  const oldKey = cacheKeyFor(ctx, "main");
  const sameMain = Boolean(ctx.main && ctx.main.path === route.path);
  ctx.main = snapshot(route);
  if (!sameMain) {
    if (oldKey) delCachedView(oldKey);
    ctx.mainVersion += 1;
  }
  addCachedView(cacheKeyFor(ctx, "main"));
  if (ctx.sub) {
    const oldSubKey = cacheKeyFor(ctx, "sub");
    if (oldSubKey) delCachedView(oldSubKey);
    ctx.sub = null;
    // Force a fresh sub-page instance next time one is opened in this tab.
    ctx.subVersion += 1;
  }
}

/** Route (sub-page if one is open in that tab, otherwise main page) to restore. */
export function tabRestorePath(key) {
  const ctx = state.contexts[key];
  if (ctx?.sub?.fullPath) return ctx.sub.fullPath;
  return "";
}

/** Route to restore when activating a tab. */
export function tabTarget(tab) {
  if (!tab) return "/";
  return tabRestorePath(tab.key) || tab.fullPath || tab.path || "/";
}

/** Remount the layer currently shown in this tab (refresh). */
export function refreshTabPage(key) {
  const ctx = contextFor(key);
  if (ctx.sub) {
    const oldKey = cacheKeyFor(ctx, "sub");
    if (oldKey) delCachedView(oldKey);
    ctx.subVersion += 1;
    addCachedView(cacheKeyFor(ctx, "sub"));
  } else if (ctx.main) {
    const oldKey = cacheKeyFor(ctx, "main");
    if (oldKey) delCachedView(oldKey);
    ctx.mainVersion += 1;
    addCachedView(cacheKeyFor(ctx, "main"));
  }
}

export function dropPageContext(key) {
  const ctx = state.contexts[key];
  if (!ctx) return;
  delCachedView(cacheKeyFor(ctx, "main"));
  delCachedView(cacheKeyFor(ctx, "sub"));
  delete state.contexts[key];
  if (lastOwnerKey === key) lastOwnerKey = "";
}

function nextTabAfterRemoval(index) {
  return (
    state.visitedViews[Math.min(index, state.visitedViews.length - 1)]
    || state.visitedViews[0]
    || null
  );
}

/** Remove a tab. Returns the removed keys and the tab to activate next. */
export function delView(key) {
  const index = state.visitedViews.findIndex((tab) => tab.key === key);
  if (index < 0 || state.visitedViews[index].pinned) {
    return {
      removed: [],
      target: state.visitedViews.find((tab) => tab.key === key) || null,
    };
  }
  state.visitedViews.splice(index, 1);
  dropPageContext(key);
  persist();
  return { removed: [key], target: nextTabAfterRemoval(index) };
}

/** Close every closable tab to the left of ``key``. */
export function delLeftViews(key) {
  const index = state.visitedViews.findIndex((tab) => tab.key === key);
  if (index < 0) return { removed: [], target: null };
  const removed = [];
  const kept = state.visitedViews.filter((tab, i) => {
    if (i < index && !tab.pinned) {
      removed.push(tab.key);
      return false;
    }
    return true;
  });
  if (removed.length) {
    state.visitedViews.splice(0, state.visitedViews.length, ...kept);
    removed.forEach(dropPageContext);
    persist();
  }
  return {
    removed,
    target:
      state.visitedViews.find((tab) => tab.key === key)
      || state.visitedViews[0]
      || null,
  };
}

/** Close every closable tab to the right of ``key``. */
export function delRightViews(key) {
  const index = state.visitedViews.findIndex((tab) => tab.key === key);
  if (index < 0) return { removed: [], target: null };
  const removed = [];
  const kept = state.visitedViews.filter((tab, i) => {
    if (i > index && !tab.pinned) {
      removed.push(tab.key);
      return false;
    }
    return true;
  });
  if (removed.length) {
    state.visitedViews.splice(0, state.visitedViews.length, ...kept);
    removed.forEach(dropPageContext);
    persist();
  }
  return {
    removed,
    target:
      state.visitedViews.find((tab) => tab.key === key)
      || state.visitedViews[0]
      || null,
  };
}

/** Keep only the pinned tab and the given tab. */
export function delOthersViews(key) {
  const removed = state.visitedViews
    .filter((tab) => !tab.pinned && tab.key !== key)
    .map((tab) => tab.key);
  const kept = state.visitedViews.filter((tab) => tab.pinned || tab.key === key);
  const list = kept.length ? kept : [{ ...HOME }];
  state.visitedViews.splice(0, state.visitedViews.length, ...list);
  removed.forEach(dropPageContext);
  persist();
  return {
    removed,
    target:
      state.visitedViews.find((tab) => tab.key === key)
      || state.visitedViews[0]
      || null,
  };
}

/** Close every tab except the pinned home tab. */
export function delAllViews() {
  const home = state.visitedViews.find((tab) => tab.pinned) || { ...HOME };
  const removed = state.visitedViews
    .filter((tab) => !tab.pinned)
    .map((tab) => tab.key);
  state.visitedViews.splice(0, state.visitedViews.length, home);
  removed.forEach(dropPageContext);
  // Also drop contexts of tab-less pages (通知中心 / 修改密码 …).
  Object.keys(state.contexts).forEach((key) => {
    if (key !== home.key) dropPageContext(key);
  });
  persist();
  return { removed, target: home };
}

/**
 * RuoYi-style store facade: `const store = useTagsViewStore()` exposes the
 * reactive `visitedViews` / `cachedViews` lists and the add / delete /
 * refresh actions used by the TagsView and AppMain components.
 */
const store = {
  get visitedViews() {
    return state.visitedViews;
  },
  get cachedViews() {
    return state.cachedViews;
  },
  get contexts() {
    return state.contexts;
  },
  addView(route, ownerRoute) {
    addVisitedView(route, ownerRoute);
    recordPageRoute(route);
  },
  addVisitedView,
  addCachedView,
  delView,
  delCachedView,
  delLeftViews,
  delRightViews,
  delOthersViews,
  delAllViews,
  refreshView: refreshTabPage,
  recordPageRoute,
  navTitle,
  tabTarget,
  tabRestorePath,
  pageContext,
  viewCacheKey,
};

export function useTagsViewStore() {
  return store;
}
