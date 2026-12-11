<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessageBox, ElNotification } from "element-plus";
import { api, session, logout } from "../api";

const route = useRoute();
const router = useRouter();
const collapsed = ref(false);
const unreadCount = ref(0);
const unreadTodos = ref(0);
let unreadTimer = null;
let notifiedTodos = null; // last todo count we popped a notification for

const user = computed(() => session.user || {});
const meta = computed(() => session.meta || {});
const perms = computed(() => meta.value.permissions || {});

const activeMenu = computed(() => {
  if (route.path.startsWith("/contracts")) return "/contracts";
  if (route.path.startsWith("/groups/summary")) return "/groups/summary";
  if (route.path.startsWith("/groups")) return "/groups";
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

async function loadUnread(notify = false) {
  try {
    const response = await api.get("/notifications/unread-count");
    const todos = response.data.todos || 0;
    const previous = notifiedTodos;
    unreadCount.value = response.data.count || 0;
    unreadTodos.value = todos;

    // Pop a reminder the moment approval reaches the current user. Skip the
    // very first load so a fresh login doesn't spam an alert for old items.
    if (notify && previous !== null && todos > previous) {
      ElNotification({
        title: "新的待审批提醒",
        message: `你有 ${todos} 条合同等待审批，请及时处理。`,
        type: "warning",
        duration: 6000,
        onClick: () => router.push("/approvals"),
      });
    }
    notifiedTodos = todos;
  } catch (error) {
    // Ignore badge refresh failures; navigation still works.
  }
}

onMounted(() => {
  loadUnread();
  // Poll so a just-approved contract surfaces on the approver's screen
  // without requiring a manual refresh.
  unreadTimer = window.setInterval(() => loadUnread(true), 15000);
});
onUnmounted(() => {
  if (unreadTimer) window.clearInterval(unreadTimer);
});
watch(() => route.fullPath, () => loadUnread());
</script>

<template>
  <el-container class="app-shell">
    <el-aside :width="collapsed ? '64px' : '224px'" class="app-aside">
      <div class="brand">
        <span class="brand-mark"><el-icon><DocumentChecked /></el-icon></span>
        <span v-show="!collapsed" class="brand-text">
          <span class="brand-title">合同管理</span>
          <span class="brand-sub">CONTRACT HUB</span>
        </span>
      </div>

      <el-menu :default-active="activeMenu" :collapse="collapsed" class="app-menu" router>
        <el-menu-item index="/">
          <el-icon><Grid /></el-icon>
          <template #title>工作台</template>
        </el-menu-item>
        <el-menu-item index="/contracts">
          <el-icon><FolderOpened /></el-icon>
          <template #title>合同台账</template>
        </el-menu-item>
        <el-menu-item index="/approvals">
          <el-icon><Inbox /></el-icon>
          <template #title>我的待办</template>
        </el-menu-item>

        <template v-if="perms.can_manage_groups">
          <el-sub-menu index="group">
            <template #title>
              <el-icon><Share /></el-icon>
              <span>分组管理</span>
            </template>
            <el-menu-item index="/groups">分组维护</el-menu-item>
            <el-menu-item index="/groups/summary">分组汇总</el-menu-item>
          </el-sub-menu>
        </template>

        <el-menu-item v-if="perms.can_manage_templates" index="/templates">
          <el-icon><Files /></el-icon>
          <template #title>模板管理</template>
        </el-menu-item>

        <template v-if="perms.is_admin">
          <el-sub-menu index="admin">
            <template #title>
              <el-icon><Setting /></el-icon>
              <span>系统管理</span>
            </template>
            <el-menu-item index="/admin/users">用户与角色</el-menu-item>
            <el-menu-item index="/admin/departments">部门管理</el-menu-item>
            <el-menu-item index="/admin/flows">审批流程</el-menu-item>
            <el-menu-item index="/admin/dictionaries">数据字典</el-menu-item>
            <el-menu-item index="/admin/email-settings">邮件设置</el-menu-item>
            <el-menu-item index="/admin/logs">操作日志</el-menu-item>
          </el-sub-menu>
        </template>
      </el-menu>

      <div v-show="!collapsed" class="aside-foot">轻量合同管理系统 v2.0</div>
    </el-aside>

    <el-container>
      <el-header class="app-header">
        <div class="header-left">
          <el-button text @click="collapsed = !collapsed">
            <el-icon><component :is="collapsed ? 'Expand' : 'Fold'" /></el-icon>
          </el-button>
          <div>
            <div class="header-title">{{ pageTitle }}</div>
            <div class="header-crumb">合同全生命周期管理</div>
          </div>
        </div>

        <div class="header-right">
          <el-button text @click="go('/contracts/new')">
            <el-icon><Plus /></el-icon>新建合同
          </el-button>
          <el-badge :value="unreadCount" :hidden="!unreadCount" :max="99" class="notice-bell">
            <el-button text circle @click="go('/notifications')"
                       :title="unreadTodos ? `通知中心 · ${unreadTodos} 条待你审批` : '通知中心'">
              <el-icon><Bell /></el-icon>
            </el-button>
          </el-badge>
          <el-dropdown trigger="click">
            <span class="user-chip">
              <el-avatar :size="30" class="user-avatar">{{ initials }}</el-avatar>
              <span class="user-name">{{ user.display_name }}</span>
              <el-tag size="small" type="info" effect="plain">{{ user.role_label }}</el-tag>
              <el-icon><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>{{ user.username }} · {{ user.department || '未设部门' }}</el-dropdown-item>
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

      <el-main class="app-main">
        <div class="page">
          <router-view />
        </div>
      </el-main>
    </el-container>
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
</style>
