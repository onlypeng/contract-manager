<script setup>
import { computed, nextTick, onMounted, onUnmounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  activeTabKeyFor,
  pageContext,
  useTagsViewStore,
  viewCacheKey,
} from "../store/tagsView";
import { cachedShell, pruneShells, resolveLayerView, routeViewVersion } from "./pageCache";

/**
 * Page renderer — RuoYi-Vue3's `AppMain` blueprint adapted to the layered
 * page model: every tab has a main page layer and, when the user drills into
 * a sub-page (contract detail / editor / flow designer …), a sub-page layer
 * on top of it. Both layers are cached through KeepAlive's `include` list
 * (`cachedViews` from the tagsView store), so switching tabs keeps each tab's
 * filters, pagination, selection and scroll position alive.
 */
const route = useRoute();
const router = useRouter();
const store = useTagsViewStore();

const activeTabKey = computed(() => activeTabKeyFor(route));
const activeContext = computed(() =>
  pageContext(activeTabKey.value || route.path || "/")
);
const mainLocation = computed(() => {
  const main = activeContext.value.main;
  return main ? router.resolve(main.fullPath) : null;
});
const subLocation = computed(() => {
  const sub = activeContext.value.sub;
  return sub ? router.resolve(sub.fullPath) : null;
});
const activeKey = computed(() => activeTabKey.value || route.path || "/");
// Cache names encode tab context id + layer path + refresh version.
const mainKey = computed(() => viewCacheKey(activeKey.value, "main"));
const subKey = computed(() => viewCacheKey(activeKey.value, "sub"));

// Resolve each layer's component directly (instead of <router-view>) so a lazy
// component for a route that was not the navigation target is loaded properly
// and never rendered as a raw Promise. Route props (e.g. external: true) are
// forwarded the same way RouterView does.
const mainView = computed(() => {
  routeViewVersion.value;
  return mainLocation.value ? resolveLayerView(mainLocation.value) : null;
});
const subView = computed(() => {
  routeViewVersion.value;
  return subLocation.value ? resolveLayerView(subLocation.value) : null;
});

// KeepAlive prunes entries whose names leave cachedViews; release the matching
// named shells as well so the registry never accumulates stale wrappers.
watch(
  () => [...store.cachedViews],
  (keys) => pruneShells(keys)
);

// ---- Per-tab/per-layer scroll memory --------------------------------------
// Remember where the user was scrolled in each tab layer so returning restores
// the same viewport (key: tab path for main layer, "tab::sub:fullPath" for sub).
const scrollByKey = new Map();
let scrollRaf = 0;

const scrollKey = computed(() => {
  const tab = activeTabKey.value;
  if (!tab) return "";
  const sub = subLocation.value;
  return sub ? `${tab}::sub:${sub.fullPath}` : tab;
});

function rememberScroll() {
  if (scrollRaf) return;
  scrollRaf = window.requestAnimationFrame(() => {
    scrollRaf = 0;
    const key = scrollKey.value;
    if (key) scrollByKey.set(key, window.scrollY || 0);
  });
}

onMounted(() => {
  window.addEventListener("scroll", rememberScroll, { passive: true });
});
onUnmounted(() => {
  window.removeEventListener("scroll", rememberScroll);
  if (scrollRaf) window.cancelAnimationFrame(scrollRaf);
});

watch(scrollKey, async (next) => {
  if (!next) return;
  await nextTick();
  const top = scrollByKey.get(next) || 0;
  if (Math.abs((window.scrollY || 0) - top) > 1) {
    window.scrollTo({ top, left: 0 });
  }
});

// Drop remembered scroll positions of closed tabs (reopening starts at top).
watch(
  () => store.visitedViews.map((tab) => tab.key).join("|"),
  () => {
    const open = new Set(store.visitedViews.map((tab) => tab.key));
    for (const key of [...scrollByKey.keys()]) {
      const tabKey = key.includes("::sub:") ? key.split("::sub:")[0] : key;
      if (!open.has(tabKey)) scrollByKey.delete(key);
    }
  }
);
</script>

<template>
  <el-main class="app-main">
    <div v-show="mainLocation" class="page page-main">
      <keep-alive :include="store.cachedViews" :max="40">
        <component
          :is="cachedShell(mainKey, mainView && mainView.component)"
          v-if="mainView && mainView.component"
          :key="mainKey"
          v-bind="mainView.props"
          v-show="!subLocation"
        />
      </keep-alive>
    </div>
    <div v-show="subLocation" class="page page-sub">
      <keep-alive :include="store.cachedViews" :max="40">
        <component
          :is="cachedShell(subKey, subView && subView.component)"
          v-if="subView && subView.component"
          :key="subKey"
          v-bind="subView.props"
        />
      </keep-alive>
    </div>
  </el-main>
</template>
