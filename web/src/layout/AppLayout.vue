<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessageBox, ElNotification } from "element-plus";
import { session, unread, logout, refreshUnread } from "../api";
import { useViewport } from "../viewport";
import { todoBellTitle, todoPopupTitle, todoPopupMessage } from "../noticeText";
import {
  useTabs, openTab, closeTab, closeOtherTabs, closeAllTabs,
  closeLeftTabs, closeRightTabs, tabOwnerPath, isNavPath, pageOwnerKey,
  pageContext, recordPageRoute, refreshTabPage, tabRestorePath,
} from "../tabs";

const route = useRoute();
const router = useRouter();
const { isMobile } = useViewport();
const { tabs } = useTabs();
// Phones start with the icon-only rail so the content keeps enough width.
const collapsed = ref(isMobile.value);
// The menu switches to icon mode slightly after the rail width animation:
// keeping the expanded menu while collapsing lets labels clip smoothly and
// keeps icon positions identical, so nothing jumps mid-transition.
const menuCollapsed = ref(isMobile.value);
const ASIDE_ANIM_MS = 260;
let collapseTimer = null;

function applyCollapsed(value, immediate = false) {
  if (collapseTimer) window.clearTimeout(collapseTimer);
  collapseTimer = null;
  if (value) {
    collapsed.value = true;
    if (immediate) {
      menuCollapsed.value = true;
    } else {
      collapseTimer = window.setTimeout(() => {
        menuCollapsed.value = true;
        collapseTimer = null;
      }, ASIDE_ANIM_MS);
    }
  } else {
    menuCollapsed.value = false;
    collapsed.value = false;
  }
}
const unreadCount = computed(() => unread.count);
const unreadTodos = computed(() => unread.todos);
let unreadTimer = null;
let notifiedTodos = null; // last todo count we popped a notification for

const user = computed(() => session.user || {});
const meta = computed(() => session.meta || {});
const perms = computed(() => meta.value.permissions || {});
const menus = computed(() => perms.value.menus || {});
const orgMenuVisible = computed(() =>
  ["users", "departments", "positions"].some((key) => menus.value[key])
);
const settingsMenuVisible = computed(() =>
  ["dictionaries", "email", "logs", "system_upgrade"].some((key) => menus.value[key])
);

const activeMenu = computed(() => {
  if (route.path.startsWith("/contracts") || route.path.startsWith("/signed-contracts")) return "/contracts";
  if (route.path.startsWith("/groups/summary")) return "/groups/summary";
  if (route.path.startsWith("/groups")) return "/groups";
  if (route.path.startsWith("/templates")) return "/templates";
  return route.path;
});

const pageTitle = computed(() => route.meta.title || "工作台");
const appVersion = computed(() => session.meta?.version || "2.0");

const initials = computed(() => (user.value.display_name || "?").slice(0, 1));

async function handleLogout() {
  try {
    await ElMessageBox.confirm("退出后需要重新登录，确定继续？", "退出登录", {
      confirmButtonText: "退出",
      cancelButtonText: "取消",
      type: "warning",
    });
  } catch (error) {
    return;
  }
  logout();
}

function go(path) {
  router.push(path);
}

const railTip = ref({ visible: false, label: "", top: 0, left: 0 });

function hideRailTip() {
  if (railTip.value.visible) railTip.value = { visible: false, label: "", top: 0, left: 0 };
}

// Custom label tooltip for the icon-only rail: a single element updated on
// hover, so sweeping the mouse across icons never leaves the previous title
// behind (Element Plus' built-in tooltip has a 200ms close delay).
function onRailOver(event) {
  if (!collapsed.value) return;
  const item = event.target.closest?.("[data-rail-label]");
  if (!item) {
    hideRailTip();
    return;
  }
  const label = item.dataset?.railLabel || "";
  if (!label) {
    hideRailTip();
    return;
  }
  if (railTip.value.visible && railTip.value.label === label) return;
  const rect = item.getBoundingClientRect();
  railTip.value = {
    visible: true,
    label,
    top: Math.min(Math.max(rect.top + rect.height / 2, 20), window.innerHeight - 20),
    left: rect.right + 12,
  };
}

function toggleAside() {
  hideRailTip();
  applyCollapsed(!collapsed.value);
}

// On phones the expanded rail is an overlay, so close it once a route is picked.
function onMenuSelect() {
  hideRailTip();
  if (isMobile.value) applyCollapsed(true);
}

watch(isMobile, (mobile) => {
  hideRailTip();
  applyCollapsed(mobile, true);
});
watch(collapsed, hideRailTip);
watch(() => route.fullPath, hideRailTip);

async function loadUnread(notify = false) {
  const previous = notifiedTodos;
  await refreshUnread();
  const todos = unread.todos;

  // Pop a reminder the moment approval reaches the current user. Skip the
  // very first load so a fresh login doesn't spam an alert for old items.
  if (notify && previous !== null && todos > previous) {
    ElNotification({
      title: todoPopupTitle,
      message: todoPopupMessage(todos),
      type: "warning",
      duration: 6000,
      onClick: () => router.push("/approvals"),
    });
  }
  notifiedTodos = todos;
}

onMounted(() => {
  loadUnread();
  // Poll so a just-approved contract surfaces on the approver's screen
  // without requiring a manual refresh.
  unreadTimer = window.setInterval(() => loadUnread(true), 15000);
  document.addEventListener("click", closeTabMenu);
  document.addEventListener("contextmenu", closeTabMenu);
});
onUnmounted(() => {
  if (unreadTimer) window.clearInterval(unreadTimer);
  if (collapseTimer) window.clearTimeout(collapseTimer);
  document.removeEventListener("click", closeTabMenu);
  document.removeEventListener("contextmenu", closeTabMenu);
});
watch(() => route.fullPath, () => loadUnread());

// ---- Multi-instance page tabs ---------------------------------------------
// Sub-pages (new contract, detail, edit…) keep the owning nav tab highlighted
// instead of spawning a tab of their own.
const activeTabKey = computed(() => {
  const owner = pageOwnerKey(route);
  if (owner && isNavPath(owner)) return owner;
  const fallback = tabOwnerPath(route.path);
  return fallback && isNavPath(fallback) ? fallback : "";
});

// ---- Layered page rendering ----------------------------------------------
// Each tab keeps a main navigation page mounted and, when the user drills
// into a sub-page, renders that sub-page in its own layer. Refresh keys are
// per layer, so reloading a sub-page never remounts the main page behind it.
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
// Cache keys include the tab context id + path (not fullPath, so query-only
// changes like filters do not remount the page) + the refresh version.
const mainKey = computed(() =>
  `${activeContext.value.id || 0}:${activeContext.value.main?.path || ""}#${activeContext.value.mainVersion}`
);
const subKey = computed(() =>
  `${activeContext.value.id || 0}:${activeContext.value.sub?.fullPath || ""}#${activeContext.value.subVersion}`
);

// ---- Per-tab/per-layer scroll memory --------------------------------------
// Page tabs keep their main & sub component instances alive; also remember
// where the user was scrolled in each tab layer so returning restores the
// same viewport (key: tab path for main layer, "tab::sub:fullPath" for sub).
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
  () => tabs.map((tab) => tab.key).join("|"),
  () => {
    const open = new Set(tabs.map((tab) => tab.key));
    for (const key of [...scrollByKey.keys()]) {
      const tabKey = key.includes("::sub:") ? key.split("::sub:")[0] : key;
      if (!open.has(tabKey)) scrollByKey.delete(key);
    }
  }
);

function syncTab() {
  if (route.path && route.path !== "/login") {
    if (isNavPath(route.path)) {
      openTab(route);
    } else {
      // A sub-page opened directly by URL still belongs to a nav tab.
      const owner = pageOwnerKey(route);
      if (owner && isNavPath(owner)) openTab(router.resolve(owner));
    }
    recordPageRoute(route);
  }
}

watch(() => route.fullPath, syncTab, { immediate: true });

// Route to restore when activating a tab: the sub-page it was last showing
// (e.g. contract detail) if any, otherwise its main page.
function tabTarget(tab) {
  if (!tab) return "/";
  const subPath = tabRestorePath(tab.key);
  return subPath || tab.fullPath || tab.path || "/";
}

function selectTab(tab) {
  const active = activeTabKey.value === tab.key;
  // Clicking the active tab returns to its main page (leaving a detail/editor);
  // clicking another tab restores exactly where that tab was left.
  const target = active ? (tab.fullPath || tab.path) : tabTarget(tab);
  if (route.fullPath === target) return;
  router.push(target);
}

function removeTab(tab) {
  const wasActive = activeTabKey.value === tab.key;
  const next = closeTab(tab.key);
  if (wasActive && next) router.push(tabTarget(next));
}

async function refreshTab(key) {
  const tab = tabs.find((item) => item.key === key);
  if (!tab) return;
  if (activeTabKey.value === key) {
    // Only the visible layer is remounted; the router-view keys carry the
    // per-layer version so a sub-page refresh never touches its main page.
    refreshTabPage(key);
    return;
  }
  // Refreshing another tab: activate the page it was showing, then remount
  // just that layer — no full-page navigation, no other tab is reloaded.
  await router.push(tabTarget(tab));
  refreshTabPage(key);
}

function onTabCommand(command, key = activeTabKey.value || route.path) {
  const current = activeTabKey.value || route.path;
  if (command === "refresh") {
    refreshTab(key);
  } else if (command === "close") {
    removeTab({ key });
  } else if (command === "left" || command === "right") {
    const result = command === "left" ? closeLeftTabs(key) : closeRightTabs(key);
    if (result.removed.includes(current) && result.target) {
      router.push(tabTarget(result.target));
    }
  } else if (command === "others") {
    const kept = closeOtherTabs(key);
    if (current !== key && kept) {
      router.push(tabTarget(kept));
    }
  } else if (command === "all") {
    const home = closeAllTabs();
    router.push(tabTarget(home));
  }
}

// ---- Tab context menu -----------------------------------------------------
const tabMenu = ref({ visible: false, x: 0, y: 0, key: "" });
const tabMenuIndex = computed(() =>
  tabs.findIndex((tab) => tab.key === tabMenu.value.key)
);
const canCloseLeft = computed(() =>
  tabMenuIndex.value > 0
  && tabs.slice(0, tabMenuIndex.value).some((tab) => !tab.pinned)
);
const canCloseRight = computed(() =>
  tabMenuIndex.value >= 0
  && tabs.slice(tabMenuIndex.value + 1).some((tab) => !tab.pinned)
);
const canCloseOthers = computed(() =>
  tabs.some((tab) => !tab.pinned && tab.key !== tabMenu.value.key)
);

function canCloseLeftOf(key) {
  const index = tabs.findIndex((tab) => tab.key === key);
  return index > 0 && tabs.slice(0, index).some((tab) => !tab.pinned);
}

function canCloseRightOf(key) {
  const index = tabs.findIndex((tab) => tab.key === key);
  return index >= 0 && tabs.slice(index + 1).some((tab) => !tab.pinned);
}

function openTabMenu(tab, event) {
  tabMenu.value = { visible: true, x: event.clientX, y: event.clientY, key: tab.key };
}
function closeTabMenu() {
  tabMenu.value.visible = false;
}
function runTabMenuCommand(command) {
  const key = tabMenu.value.key;
  closeTabMenu();
  onTabCommand(command, key);
}
</script>

<template>
  <el-container class="app-shell" direction="vertical">
    <div v-if="isMobile && !collapsed" class="aside-backdrop" @click="applyCollapsed(true)" />
    <el-header class="app-header">
      <div class="header-left">
        <div class="brand">
          <span class="brand-mark"><el-icon><DocumentChecked /></el-icon></span>
          <span class="brand-text">
            <span class="brand-title">合同管理</span>
            <span class="brand-sub">CONTRACT HUB</span>
          </span>
        </div>
        <div class="header-titles">
          <div class="header-title">{{ pageTitle }}</div>
          <div class="header-crumb">合同全生命周期管理</div>
        </div>
      </div>

      <div class="header-right">
        <el-button v-if="perms.can_create_contract" text @click="go('/contracts/new')">
          <el-icon><Plus /></el-icon><span class="header-create-text">新建合同</span>
        </el-button>
        <el-badge :value="unreadCount" :hidden="!unreadCount" :max="99" class="notice-bell">
          <el-button text circle @click="go('/notifications')"
                     :title="todoBellTitle(unreadTodos)">
            <el-icon><Bell /></el-icon>
          </el-button>
        </el-badge>
        <el-dropdown trigger="click">
          <span class="user-chip">
            <el-avatar :size="30" class="user-avatar">{{ initials }}</el-avatar>
            <span class="user-name">{{ user.display_name }}</span>
            <el-tag size="small" type="info" effect="plain" class="user-role">{{ user.role_label }}</el-tag>
            <el-icon><ArrowDown /></el-icon>
          </span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item disabled>{{ user.username }} · {{ user.position_name || '未设职位' }} · {{ user.department || '未设部门' }}</el-dropdown-item>
              <el-dropdown-item divided @click="go('/change-password')">
                <el-icon><Key /></el-icon> 修改密码
              </el-dropdown-item>
              <el-dropdown-item @click="handleLogout">
                <el-icon><SwitchButton /></el-icon> 退出登录
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </el-header>

    <el-container class="app-body">
      <el-aside
        :width="collapsed ? '64px' : '224px'"
        class="app-aside"
        :class="{ 'is-mobile': isMobile, 'is-open': isMobile && !collapsed, 'is-collapsed': collapsed }"
        @mouseover="onRailOver"
        @mouseleave="hideRailTip"
      >
        <button
          type="button"
          class="aside-toggle"
          :title="collapsed ? '展开导航' : '收起导航'"
          :aria-label="collapsed ? '展开导航' : '收起导航'"
          :aria-expanded="!collapsed"
          :data-rail-label="collapsed ? '展开导航' : ''"
          @click="toggleAside"
        >
          <el-icon><component :is="collapsed ? 'DArrowRight' : 'DArrowLeft'" /></el-icon>
          <span class="aside-toggle-text">收起导航</span>
        </button>

        <el-menu
          :default-active="activeMenu"
          :collapse="menuCollapsed"
          :collapse-transition="false"
          popper-class="app-menu-popper"
          class="app-menu"
          router
          @select="onMenuSelect"
        >
        <el-menu-item v-if="menus.dashboard" index="/" data-rail-label="工作台">
          <el-icon><Grid /></el-icon>
          <template #title><span class="menu-label">工作台</span></template>
        </el-menu-item>
        <el-menu-item v-if="menus.contracts" index="/contracts" data-rail-label="合同台账">
          <el-icon><FolderOpened /></el-icon>
          <template #title><span class="menu-label">合同台账</span></template>
        </el-menu-item>
        <el-menu-item v-if="menus.approvals" index="/approvals" data-rail-label="待办审批">
          <el-icon><Tickets /></el-icon>
          <template #title><span class="menu-label">待办审批</span></template>
        </el-menu-item>

        <template v-if="menus.groups || menus.contract_tags">
          <el-sub-menu index="group">
            <template #title>
              <el-icon><CollectionTag /></el-icon>
              <span class="menu-label">分组与标签</span>
            </template>
            <el-menu-item v-if="menus.groups" index="/groups">分组维护</el-menu-item>
            <el-menu-item v-if="menus.contract_tags" index="/tags">标签管理</el-menu-item>
          </el-sub-menu>
        </template>
        <el-menu-item v-if="menus.counterparties" index="/counterparties" data-rail-label="相对方管理">
          <el-icon><OfficeBuilding /></el-icon>
          <template #title><span class="menu-label">相对方管理</span></template>
        </el-menu-item>

        <el-menu-item v-if="menus.templates" index="/templates" data-rail-label="模板管理">
          <el-icon><Files /></el-icon>
          <template #title><span class="menu-label">模板管理</span></template>
        </el-menu-item>

        <template v-if="orgMenuVisible">
          <el-sub-menu index="org">
            <template #title>
              <el-icon><UserFilled /></el-icon>
              <span class="menu-label">组织管理</span>
            </template>
            <el-menu-item v-if="menus.users" index="/admin/users">用户管理</el-menu-item>
            <el-menu-item v-if="menus.departments" index="/admin/departments">部门管理</el-menu-item>
            <el-menu-item v-if="menus.positions" index="/admin/positions">职位管理</el-menu-item>
          </el-sub-menu>
        </template>
        <el-menu-item v-if="menus.flows" index="/admin/flows" data-rail-label="审批流程">
          <el-icon><Connection /></el-icon>
          <template #title><span class="menu-label">审批流程</span></template>
        </el-menu-item>
        <el-menu-item v-if="menus.company" index="/admin/company" data-rail-label="公司信息">
          <el-icon><Postcard /></el-icon>
          <template #title><span class="menu-label">公司信息</span></template>
        </el-menu-item>

        <template v-if="settingsMenuVisible">
          <el-sub-menu index="settings">
            <template #title>
              <el-icon><Setting /></el-icon>
              <span class="menu-label">系统设置</span>
            </template>
            <el-menu-item v-if="menus.dictionaries" index="/admin/dictionaries">数据字典</el-menu-item>
            <el-menu-item v-if="menus.system_upgrade" index="/admin/upgrade">系统升级</el-menu-item>
            <el-menu-item v-if="menus.email" index="/admin/email-settings">邮件设置</el-menu-item>
            <el-menu-item v-if="menus.logs" index="/admin/logs">操作日志</el-menu-item>
          </el-sub-menu>
        </template>
      </el-menu>

      <div v-show="!collapsed" class="aside-foot">轻量合同管理系统 v{{ appVersion }}</div>
      </el-aside>

      <el-container class="app-content" direction="vertical">
        <div class="page-tabs" role="tablist" aria-label="已打开的页面">
        <div class="page-tabs-scroll">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            type="button"
            class="page-tab"
            :class="{ 'is-active': tab.key === activeTabKey }"
            :title="tab.title"
            @click="selectTab(tab)"
            @contextmenu.stop.prevent="openTabMenu(tab, $event)"
          >
            <span class="page-tab-label">{{ tab.title }}</span>
            <el-icon
              v-if="!tab.pinned"
              class="page-tab-close"
              title="关闭页签"
              @click.stop="removeTab(tab)"
            ><Close /></el-icon>
          </button>
        </div>
        <el-dropdown trigger="click" @command="onTabCommand">
          <button type="button" class="page-tabs-more" title="页签操作">
            <el-icon><MoreFilled /></el-icon>
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="refresh">刷新当前页</el-dropdown-item>
              <el-dropdown-item divided command="close" :disabled="!activeTabKey || activeTabKey === '/'">关闭当前页签</el-dropdown-item>
              <el-dropdown-item command="left" :disabled="!activeTabKey || !canCloseLeftOf(activeTabKey)">关闭左侧页签</el-dropdown-item>
              <el-dropdown-item command="right" :disabled="!activeTabKey || !canCloseRightOf(activeTabKey)">关闭右侧页签</el-dropdown-item>
              <el-dropdown-item command="others">关闭其他页签</el-dropdown-item>
              <el-dropdown-item command="all">关闭全部页签</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>

        <el-main class="app-main">
          <div v-show="mainLocation" class="page page-main">
            <router-view v-slot="{ Component }" :route="mainLocation || route">
              <!-- Keep each tab's main page instance alive so filters, pagination,
                   scroll and in-page selection survive switching between tabs. -->
              <keep-alive :max="24">
                <component v-if="mainLocation" :is="Component" :key="mainKey" v-show="!subLocation" />
              </keep-alive>
            </router-view>
          </div>
          <div v-show="subLocation" class="page page-sub">
            <router-view v-slot="{ Component }" :route="subLocation || mainLocation || route">
              <!-- Sub-pages (contract detail / editor …) are also cached per tab
                   context so switching tabs and returning restores the same
                   sub-page and its internal state. -->
              <keep-alive :max="24">
                <component v-if="subLocation" :is="Component" :key="subKey" />
              </keep-alive>
            </router-view>
          </div>
        </el-main>
      </el-container>
    </el-container>

    <div
      v-if="railTip.visible"
      class="rail-tip"
      :style="{ top: railTip.top + 'px', left: railTip.left + 'px' }"
      role="tooltip"
    >{{ railTip.label }}</div>

    <div
      v-if="tabMenu.visible"
      class="tab-context-menu"
      :style="{ left: tabMenu.x + 'px', top: tabMenu.y + 'px' }"
      @click.stop
      @contextmenu.stop.prevent
    >
      <button type="button" @click="runTabMenuCommand('refresh')">
        <el-icon><Refresh /></el-icon>刷新
      </button>
      <div class="tab-menu-sep" />
      <button type="button" :disabled="tabMenu.key === '/'" @click="runTabMenuCommand('close')">
        <el-icon><Close /></el-icon>关闭当前
      </button>
      <button type="button" :disabled="!canCloseLeft" @click="runTabMenuCommand('left')">
        <el-icon><DArrowLeft /></el-icon>关闭左侧
      </button>
      <button type="button" :disabled="!canCloseRight" @click="runTabMenuCommand('right')">
        <el-icon><DArrowRight /></el-icon>关闭右侧
      </button>
      <button type="button" :disabled="!canCloseOthers" @click="runTabMenuCommand('others')">
        <el-icon><DocumentRemove /></el-icon>关闭其他
      </button>
      <button type="button" @click="runTabMenuCommand('all')">
        <el-icon><Delete /></el-icon>关闭全部
      </button>
    </div>
  </el-container>
</template>

<style scoped>
.user-chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  padding: 4px 8px;
  border-radius: 10px;
  outline: none;
}
.user-chip:hover { background: #f4f6fb; }
.user-avatar {
  background: linear-gradient(140deg, #a5b4fc, #6366f1);
  font-weight: 700;
  font-size: 13px;
}
.user-name { font-weight: 650; font-size: 13.5px; }
.notice-bell { margin: 0 4px; }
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

/* Lightweight label tooltip for the collapsed icon rail. */
.rail-tip {
  position: fixed;
  z-index: 2600;
  transform: translateY(-50%);
  padding: 5px 10px;
  border-radius: 6px;
  background: #303133;
  color: #fff;
  font-size: 12px;
  line-height: 1.45;
  white-space: nowrap;
  pointer-events: none;
  box-shadow: 0 4px 12px rgba(15, 23, 42, 0.18);
  animation: railTipIn 0.12s ease-out;
}
@keyframes railTipIn {
  from { opacity: 0; transform: translate(-4px, -50%); }
  to { opacity: 1; transform: translate(0, -50%); }
}
</style>
