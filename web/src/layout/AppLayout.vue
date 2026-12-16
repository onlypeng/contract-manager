<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessageBox, ElNotification } from "element-plus";
import { session, unread, logout, refreshUnread } from "../api";
import { useViewport } from "../viewport";
import { todoBellTitle, todoPopupTitle, todoPopupMessage } from "../noticeText";
import {
  useTabs, openTab, closeTab, closeOtherTabs, closeAllTabs,
} from "../tabs";

const route = useRoute();
const router = useRouter();
const { isMobile } = useViewport();
const { tabs } = useTabs();
// Phones start with the icon-only rail so the content keeps enough width.
const collapsed = ref(isMobile.value);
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
  ["dictionaries", "email", "logs"].some((key) => menus.value[key])
);

const activeMenu = computed(() => {
  if (route.path.startsWith("/contracts") || route.path.startsWith("/signed-contracts")) return "/contracts";
  if (route.path.startsWith("/groups/summary")) return "/groups/summary";
  if (route.path.startsWith("/groups")) return "/groups";
  if (route.path.startsWith("/templates")) return "/templates";
  return route.path;
});

const pageTitle = computed(() => route.meta.title || "工作台");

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

function toggleAside() {
  collapsed.value = !collapsed.value;
}

// On phones the expanded rail is an overlay, so close it once a route is picked.
function onMenuSelect() {
  if (isMobile.value) collapsed.value = true;
}

watch(isMobile, (mobile) => {
  collapsed.value = mobile;
});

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
  document.removeEventListener("click", closeTabMenu);
  document.removeEventListener("contextmenu", closeTabMenu);
});
watch(() => route.fullPath, () => loadUnread());

// ---- Multi-instance page tabs ---------------------------------------------
function syncTab() {
  if (route.path && route.path !== "/login") openTab(route);
}

watch(() => route.fullPath, syncTab, { immediate: true });

function selectTab(tab) {
  if (route.path === tab.key) return;
  router.push(tab.fullPath || tab.path);
}

function removeTab(tab) {
  const wasActive = route.path === tab.key;
  const next = closeTab(tab.key);
  if (wasActive && next) router.push(next.fullPath || next.path);
}

function onTabCommand(command, key = route.path) {
  if (command === "close") {
    removeTab({ key });
  } else if (command === "others") {
    const kept = closeOtherTabs(key);
    if (!tabs.value.some((t) => t.key === route.path) && kept) {
      router.push(kept.fullPath || kept.path);
    }
  } else if (command === "all") {
    const home = closeAllTabs();
    router.push(home.fullPath || "/");
  }
}

// ---- Tab context menu -----------------------------------------------------
const tabMenu = ref({ visible: false, x: 0, y: 0, key: "" });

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
  <el-container class="app-shell">
    <div v-if="isMobile && !collapsed" class="aside-backdrop" @click="collapsed = true" />
    <el-aside
      :width="collapsed ? '64px' : '224px'"
      class="app-aside"
      :class="{ 'is-mobile': isMobile, 'is-open': isMobile && !collapsed, 'is-collapsed': collapsed }"
    >
      <div
        class="brand"
        role="button"
        tabindex="0"
        :title="collapsed ? '展开导航' : '收起导航'"
        :aria-label="collapsed ? '展开导航' : '收起导航'"
        @click="toggleAside"
        @keydown.enter.prevent="toggleAside"
        @keydown.space.prevent="toggleAside"
      >
        <span class="brand-mark"><el-icon><DocumentChecked /></el-icon></span>
        <span v-show="!collapsed" class="brand-text">
          <span class="brand-title">合同管理</span>
          <span class="brand-sub">CONTRACT HUB</span>
        </span>
      </div>

      <el-menu
        :default-active="activeMenu"
        :collapse="collapsed"
        class="app-menu"
        router
        @select="onMenuSelect"
      >
        <el-menu-item v-if="menus.dashboard" index="/">
          <el-icon><Grid /></el-icon>
          <template #title>工作台</template>
        </el-menu-item>
        <el-menu-item v-if="menus.contracts" index="/contracts">
          <el-icon><FolderOpened /></el-icon>
          <template #title>合同台账</template>
        </el-menu-item>
        <el-menu-item v-if="menus.approvals" index="/approvals">
          <el-icon><Tickets /></el-icon>
          <template #title>待办审批</template>
        </el-menu-item>

        <template v-if="menus.groups || menus.group_summary">
          <el-sub-menu index="group">
            <template #title>
              <el-icon><Collection /></el-icon>
              <span>分组管理</span>
            </template>
            <el-menu-item v-if="menus.groups" index="/groups">分组维护</el-menu-item>
            <el-menu-item v-if="menus.group_summary" index="/groups/summary">分组汇总</el-menu-item>
          </el-sub-menu>
        </template>
        <el-menu-item v-if="menus.counterparties" index="/counterparties">
          <el-icon><OfficeBuilding /></el-icon>
          <template #title>相对方管理</template>
        </el-menu-item>

        <el-menu-item v-if="menus.templates" index="/templates">
          <el-icon><Files /></el-icon>
          <template #title>模板管理</template>
        </el-menu-item>

        <template v-if="orgMenuVisible">
          <el-sub-menu index="org">
            <template #title>
              <el-icon><UserFilled /></el-icon>
              <span>组织管理</span>
            </template>
            <el-menu-item v-if="menus.users" index="/admin/users">用户管理</el-menu-item>
            <el-menu-item v-if="menus.departments" index="/admin/departments">部门管理</el-menu-item>
            <el-menu-item v-if="menus.positions" index="/admin/positions">职位管理</el-menu-item>
          </el-sub-menu>
        </template>
        <el-menu-item v-if="menus.flows" index="/admin/flows">
          <el-icon><Connection /></el-icon>
          <template #title>审批流程</template>
        </el-menu-item>
        <el-menu-item v-if="menus.company" index="/admin/company">
          <el-icon><Postcard /></el-icon>
          <template #title>公司信息</template>
        </el-menu-item>

        <template v-if="settingsMenuVisible">
          <el-sub-menu index="settings">
            <template #title>
              <el-icon><Setting /></el-icon>
              <span>系统设置</span>
            </template>
            <el-menu-item v-if="menus.dictionaries" index="/admin/dictionaries">数据字典</el-menu-item>
            <el-menu-item v-if="menus.email" index="/admin/email-settings">邮件设置</el-menu-item>
            <el-menu-item v-if="menus.logs" index="/admin/logs">操作日志</el-menu-item>
          </el-sub-menu>
        </template>
      </el-menu>

      <div v-show="!collapsed" class="aside-foot">轻量合同管理系统 v2.0</div>
    </el-aside>

    <el-container>
      <el-header class="app-header">
        <div class="header-left">
          <button
            v-if="!collapsed"
            type="button"
            class="header-aside-toggle"
            title="收起导航"
            aria-label="收起导航"
            :aria-expanded="true"
            @click="toggleAside"
          >
            <el-icon><Fold /></el-icon>
          </button>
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

      <div class="page-tabs" role="tablist" aria-label="已打开的页面">
        <div class="page-tabs-scroll">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            type="button"
            class="page-tab"
            :class="{ 'is-active': tab.key === route.path }"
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
              <el-dropdown-item command="close" :disabled="route.path === '/'">关闭当前页签</el-dropdown-item>
              <el-dropdown-item command="others">关闭其他页签</el-dropdown-item>
              <el-dropdown-item command="all">关闭全部页签</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>

      <el-main class="app-main">
        <div class="page">
          <router-view />
        </div>
      </el-main>
    </el-container>

    <div
      v-if="tabMenu.visible"
      class="tab-context-menu"
      :style="{ left: tabMenu.x + 'px', top: tabMenu.y + 'px' }"
      @click.stop
      @contextmenu.stop.prevent
    >
      <button type="button" :disabled="tabMenu.key === '/'" @click="runTabMenuCommand('close')">
        <el-icon><Close /></el-icon>关闭当前
      </button>
      <button type="button" @click="runTabMenuCommand('others')">
        <el-icon><DocumentRemove /></el-icon>关闭其他
      </button>
      <button type="button" @click="runTabMenuCommand('all')">
        <el-icon><Delete /></el-icon>关闭全部
      </button>
    </div>
  </el-container>
</template>

<style scoped>
.header-aside-toggle {
  flex: none;
  width: 30px;
  height: 30px;
  padding: 0;
  border-radius: 8px;
  border: 1px solid var(--app-line);
  background: #fff;
  color: var(--app-muted);
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;
}
.header-aside-toggle .el-icon { font-size: 16px; }
.header-aside-toggle:hover {
  color: var(--app-primary);
  border-color: var(--app-primary);
  background: #f5f5ff;
}
.header-aside-toggle:focus-visible {
  outline: 2px solid var(--app-primary);
  outline-offset: 2px;
}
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
