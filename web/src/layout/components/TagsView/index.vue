<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import ScrollPane from "./ScrollPane.vue";
import {
  activeTabKeyFor,
  addVisitedView,
  isNavPath,
  pageOwnerKey,
  recordPageRoute,
  refreshTabPage,
  tabTarget,
  useTagsViewStore,
} from "../../../store/tagsView";

/**
 * Multi-instance page tabs — RuoYi-Vue3's `TagsView` blueprint.
 *
 * Keeps the store in sync with navigation (visited + cached views), renders
 * the horizontally scrollable tab strip, the right-side command dropdown and
 * the right-click context menu (refresh / close current / left / right /
 * others / all).
 */
const route = useRoute();
const router = useRouter();
const store = useTagsViewStore();
const scrollPaneRef = ref(null);
const contextMenu = ref({ visible: false, x: 0, y: 0, key: "" });

const visitedViews = computed(() => store.visitedViews);
const activeTabKey = computed(() => activeTabKeyFor(route));

// ---- Keep visited/cached views in sync with navigation --------------------
function syncRoute() {
  if (!route.path || route.path === "/login") return;
  if (isNavPath(route.path)) {
    addVisitedView(route);
  } else {
    const owner = pageOwnerKey(route);
    // A sub-page opened directly by URL still belongs to a nav tab.
    if (owner && isNavPath(owner) && !store.visitedViews.some((tab) => tab.key === owner)) {
      addVisitedView(route, router.resolve(owner));
    }
  }
  recordPageRoute(route);
  nextTick(() => scrollPaneRef.value?.moveToCurrentTag());
}

watch(() => route.fullPath, syncRoute, { immediate: true });
watch(
  () => visitedViews.value.length,
  () => nextTick(() => scrollPaneRef.value?.moveToCurrentTag())
);

// ---- Tab selection / closing ----------------------------------------------
function selectTab(tab) {
  const active = activeTabKey.value === tab.key;
  // Clicking the active tab returns to its main page (leaving a detail/editor);
  // clicking another tab restores exactly where that tab was left.
  const target = active ? (tab.fullPath || tab.path) : tabTarget(tab);
  if (route.fullPath === target) return;
  router.push(target);
}

function closeTabByKey(key) {
  const tab = visitedViews.value.find((item) => item.key === key);
  if (!tab || tab.pinned) return;
  const active = activeTabKey.value === key;
  const result = store.delView(key);
  if (active && result.target) router.push(tabTarget(result.target));
}

async function refreshTab(key) {
  const tab = visitedViews.value.find((item) => item.key === key);
  if (!tab) return;
  if (activeTabKey.value === key) {
    // Only the visible layer is remounted; the cache key carries the per-layer
    // version so refreshing a sub-page never touches the main page behind it.
    refreshTabPage(key);
    return;
  }
  // Refreshing another tab: activate the page it was showing, then remount
  // just that layer — no full-page navigation, no other tab is reloaded.
  await router.push(tabTarget(tab));
  refreshTabPage(key);
}

function runCommand(command, key = activeTabKey.value) {
  const current = activeTabKey.value;
  if (!key && command !== "all") return;
  if (command === "refresh") {
    refreshTab(key);
  } else if (command === "close") {
    closeTabByKey(key);
  } else if (command === "left" || command === "right") {
    const result = command === "left" ? store.delLeftViews(key) : store.delRightViews(key);
    if (result.removed.includes(current) && result.target) {
      router.push(tabTarget(result.target));
    }
  } else if (command === "others") {
    const result = store.delOthersViews(key);
    if (current !== key && result.target) {
      router.push(tabTarget(result.target));
    }
  } else if (command === "all") {
    const result = store.delAllViews();
    router.push(tabTarget(result.target));
  }
}

// ---- "More" dropdown (operations on the active tab) -----------------------
const activeIndex = computed(() =>
  visitedViews.value.findIndex((tab) => tab.key === activeTabKey.value)
);
const canCloseActive = computed(() => {
  const tab = visitedViews.value[activeIndex.value];
  return Boolean(tab && !tab.pinned);
});
const canCloseLeftOfActive = computed(() =>
  activeIndex.value > 0
  && visitedViews.value.slice(0, activeIndex.value).some((tab) => !tab.pinned)
);
const canCloseRightOfActive = computed(() =>
  activeIndex.value >= 0
  && visitedViews.value.slice(activeIndex.value + 1).some((tab) => !tab.pinned)
);
const canCloseOthersOfActive = computed(() =>
  visitedViews.value.some((tab) => !tab.pinned && tab.key !== activeTabKey.value)
);

// ---- Right-click context menu ---------------------------------------------
const menuTab = computed(() =>
  visitedViews.value.find((tab) => tab.key === contextMenu.value.key)
);
const menuIndex = computed(() =>
  visitedViews.value.findIndex((tab) => tab.key === contextMenu.value.key)
);
const menuCanClose = computed(() => Boolean(menuTab.value && !menuTab.value.pinned));
const menuCanLeft = computed(() =>
  menuIndex.value > 0
  && visitedViews.value.slice(0, menuIndex.value).some((tab) => !tab.pinned)
);
const menuCanRight = computed(() =>
  menuIndex.value >= 0
  && visitedViews.value.slice(menuIndex.value + 1).some((tab) => !tab.pinned)
);
const menuCanOthers = computed(() =>
  visitedViews.value.some((tab) => !tab.pinned && tab.key !== contextMenu.value.key)
);

function openMenu(tab, event) {
  const width = 164;
  const height = 236;
  contextMenu.value = {
    visible: true,
    x: Math.max(8, Math.min(event.clientX, window.innerWidth - width - 8)),
    y: Math.max(8, Math.min(event.clientY, window.innerHeight - height - 8)),
    key: tab.key,
  };
}

function closeMenu() {
  if (contextMenu.value.visible) contextMenu.value.visible = false;
}

function onMenuCommand(command) {
  const key = contextMenu.value.key;
  contextMenu.value.visible = false;
  runCommand(command, key);
}

function onKeydown(event) {
  if (event.key === "Escape") closeMenu();
}

onMounted(() => {
  document.addEventListener("click", closeMenu);
  document.addEventListener("contextmenu", closeMenu);
  document.addEventListener("keydown", onKeydown);
});
onUnmounted(() => {
  document.removeEventListener("click", closeMenu);
  document.removeEventListener("contextmenu", closeMenu);
  document.removeEventListener("keydown", onKeydown);
});
</script>

<template>
  <div class="page-tabs" role="tablist" aria-label="已打开的页面">
    <ScrollPane ref="scrollPaneRef">
      <button
        v-for="tab in visitedViews"
        :key="tab.key"
        type="button"
        class="page-tab tags-view-item"
        :class="{ 'is-active': tab.key === activeTabKey }"
        :data-path="tab.key"
        :title="tab.title"
        @click="selectTab(tab)"
        @click.middle.prevent="closeTabByKey(tab.key)"
        @contextmenu.stop.prevent="openMenu(tab, $event)"
      >
        <span class="page-tab-label">{{ tab.title }}</span>
        <el-icon
          v-if="!tab.pinned"
          class="page-tab-close"
          title="关闭页签"
          @click.stop="closeTabByKey(tab.key)"
        ><Close /></el-icon>
      </button>
    </ScrollPane>

    <el-dropdown trigger="click" @command="runCommand">
      <button type="button" class="page-tabs-more" title="页签操作">
        <el-icon><MoreFilled /></el-icon>
      </button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item command="refresh">刷新当前页</el-dropdown-item>
          <el-dropdown-item divided command="close" :disabled="!canCloseActive">
            关闭当前页签
          </el-dropdown-item>
          <el-dropdown-item command="left" :disabled="!canCloseLeftOfActive">
            关闭左侧页签
          </el-dropdown-item>
          <el-dropdown-item command="right" :disabled="!canCloseRightOfActive">
            关闭右侧页签
          </el-dropdown-item>
          <el-dropdown-item command="others" :disabled="!canCloseOthersOfActive">
            关闭其他页签
          </el-dropdown-item>
          <el-dropdown-item command="all">关闭全部页签</el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>

    <div
      v-if="contextMenu.visible"
      class="tab-context-menu"
      :style="{ left: contextMenu.x + 'px', top: contextMenu.y + 'px' }"
      @click.stop
      @contextmenu.stop.prevent
    >
      <button type="button" @click="onMenuCommand('refresh')">
        <el-icon><Refresh /></el-icon>刷新
      </button>
      <div class="tab-menu-sep" />
      <button type="button" :disabled="!menuCanClose" @click="onMenuCommand('close')">
        <el-icon><Close /></el-icon>关闭当前
      </button>
      <button type="button" :disabled="!menuCanLeft" @click="onMenuCommand('left')">
        <el-icon><DArrowLeft /></el-icon>关闭左侧
      </button>
      <button type="button" :disabled="!menuCanRight" @click="onMenuCommand('right')">
        <el-icon><DArrowRight /></el-icon>关闭右侧
      </button>
      <button type="button" :disabled="!menuCanOthers" @click="onMenuCommand('others')">
        <el-icon><DocumentRemove /></el-icon>关闭其他
      </button>
      <button type="button" @click="onMenuCommand('all')">
        <el-icon><Delete /></el-icon>关闭全部
      </button>
    </div>
  </div>
</template>

<style scoped>
.tab-context-menu {
  position: fixed;
  z-index: 3000;
  min-width: 148px;
  padding: 5px;
  background: #fff;
  border: 1px solid var(--app-line);
  border-radius: 10px;
  box-shadow: 0 12px 32px rgba(15, 23, 42, 0.18);
}
.tab-menu-sep {
  height: 1px;
  margin: 4px 6px;
  background: var(--app-line);
}
.tab-context-menu button {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--app-ink);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.tab-context-menu button:hover { background: #f4f6fb; color: var(--app-primary); }
.tab-context-menu button:disabled { opacity: 0.45; cursor: not-allowed; }
.tab-context-menu button:disabled:hover { background: transparent; color: var(--app-ink); }
</style>
