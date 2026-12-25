<script setup>
import { computed, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, refreshUnread } from "../api";
import { TODO_LABEL, todoBadge } from "../noticeText";
import { usePermissions } from "../permissions";
import { useRowBusy, useTableLoader } from "../asyncTable";

const router = useRouter();
const { can } = usePermissions();
const { isBusy, run: runRow } = useRowBusy();
const busy = ref(false);
const items = ref([]);
const unreadCount = ref(0);
const unreadTodos = ref(0);
const query = reactive({ keyword: "", unreadOnly: false, type: "all" });

const isTodo = (item) => item.notify_type === "approval_todo";

const filtered = computed(() => {
  const keyword = query.keyword.trim().toLowerCase();
  return items.value.filter((item) => {
    if (query.unreadOnly && item.is_read) return false;
    if (!keyword) return true;
    return (
      (item.title || "").toLowerCase().includes(keyword) ||
      (item.body || "").toLowerCase().includes(keyword) ||
      (item.contract_no || "").toLowerCase().includes(keyword)
    );
  });
});

function searchPath() {
  const params = new URLSearchParams();
  if (query.type !== "all") params.set("type", query.type);
  if (query.unreadOnly) params.set("unread", "1");
  const qs = params.toString();
  return `/notifications${qs ? `?${qs}` : ""}`;
}

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get(searchPath());
  if (isStale()) return;
  items.value = response.data.items || [];
  unreadCount.value = response.data.unread_count || 0;
  unreadTodos.value = response.data.unread_todos || 0;
});

async function markRead(row) {
  if (row.is_read) return;
  await runRow(row, "read", async () => {
    try {
      await api.post(`/notifications/${row.id}/read`, {});
      row.is_read = 1;
      row.read_at = new Date().toISOString().slice(0, 19).replace("T", " ");
      unreadCount.value = Math.max(0, unreadCount.value - 1);
      if (isTodo(row)) unreadTodos.value = Math.max(0, unreadTodos.value - 1);
      refreshUnread();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function markAll() {
  busy.value = true;
  try {
    const response = await api.post("/notifications/read-all", {});
    ElMessage.success(response.message);
    refresh();
    refreshUnread();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    busy.value = false;
  }
}

async function removeRow(row) {
  await runRow(row, "delete", async () => {
    try {
      await api.del(`/notifications/${row.id}`);
      items.value = items.value.filter((item) => item.id !== row.id);
      if (!row.is_read) {
        unreadCount.value = Math.max(0, unreadCount.value - 1);
        if (isTodo(row)) unreadTodos.value = Math.max(0, unreadTodos.value - 1);
      }
      refreshUnread();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function purgeInvalid() {
  busy.value = true;
  try {
    const response = await api.del("/notifications/invalid");
    ElMessage.success(response.message);
    refresh();
    refreshUnread();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    busy.value = false;
  }
}

async function openContract(row) {
  await markRead(row);
  if (row.contract_id) router.push(`/contracts/${row.contract_id}`);
}

async function goApprovals(row) {
  await markRead(row);
  router.push("/approvals");
}

watch(() => [query.type, query.unreadOnly], reload);
</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">通知中心</div>
        <div class="page-heading-sub">站内审批提醒与合同到期通知</div>
      </div>
      <div class="page-actions">
        <el-button :loading="busy" :disabled="!unreadCount" @click="markAll">
          <el-icon><CircleCheck /></el-icon>全部标为已读
        </el-button>
        <el-button v-if="can('notification:manage')" :loading="busy" @click="purgeInvalid">
          <el-icon><Delete /></el-icon>清理失效通知
        </el-button>
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Bell /></el-icon>我的通知</span>
        <div class="notice-tools">
          <el-radio-group v-model="query.type" size="small">
            <el-radio-button value="all">全部</el-radio-button>
            <el-radio-button value="approval_todo">{{ TODO_LABEL }}</el-radio-button>
            <el-radio-button value="approval_completed">审批完成</el-radio-button>
          </el-radio-group>
          <el-input v-model="query.keyword" clearable placeholder="搜索标题 / 内容 / 合同编号" style="width: 240px" />
          <el-checkbox v-model="query.unreadOnly">只看未读</el-checkbox>
        </div>
      </div>

      <div v-if="filtered.length" v-loading="loading" class="notice-list">
        <div
          v-for="item in filtered"
          :key="item.id"
          class="notice-row"
          :class="{ unread: !item.is_read, 'is-todo': isTodo(item), 'is-busy': isBusy(item, 'read') || isBusy(item, 'delete') }"
          @click="markRead(item)"
        >
          <div class="notice-icon" :class="isTodo(item) ? 'todo' : ''">
            <el-icon><component :is="isTodo(item) ? 'Clock' : 'CircleCheckFilled'" /></el-icon>
          </div>
          <div class="notice-main">
            <div class="notice-head">
              <el-tag v-if="isTodo(item)" size="small" type="warning" effect="light">{{ TODO_LABEL }}</el-tag>
              <el-tag v-else size="small" type="success" effect="light">审批完成</el-tag>
              <strong>{{ item.title }}</strong>
              <span v-if="!item.is_read" class="notice-dot"></span>
            </div>
            <div class="notice-body">{{ item.body }}</div>
            <div class="notice-meta">
              <span class="mono">{{ item.contract_no || "-" }}</span>
              <span>· {{ item.created_at }}</span>
              <span v-if="item.is_read">· 已读 {{ item.read_at }}</span>
            </div>
          </div>
          <div class="notice-action">
            <el-button v-if="isTodo(item)" type="warning" size="small" plain @click.stop="goApprovals(item)">
              <el-icon><EditPen /></el-icon>去审批
            </el-button>
            <el-button v-else-if="item.contract_id" link type="primary" @click.stop="openContract(item)">查看合同</el-button>
            <el-button link type="danger" size="small" @click.stop="removeRow(item)">
              <el-icon><Delete /></el-icon>删除
            </el-button>
          </div>
        </div>
      </div>
      <div v-else class="empty-state"><el-icon><Bell /></el-icon>暂无通知</div>
    </div>
  </div>
</template>

<style scoped>
.notice-tools { display: flex; gap: 12px; align-items: center; }
.notice-list { padding: 4px 0; }
.notice-row {
  display: flex; gap: 12px; align-items: flex-start;
  padding: 14px 18px; border-bottom: 1px solid var(--app-line, #eef0f5);
  cursor: pointer; transition: background .15s;
}
.notice-row:last-child { border-bottom: none; }
.notice-row:hover { background: var(--app-bg-soft, #f8f9fc); }
.notice-row.unread { background: rgba(99, 102, 241, .05); }
.notice-row.is-busy { opacity: .6; pointer-events: none; }
.notice-row.is-busy { opacity: .6; pointer-events: none; }
.notice-row.is-todo.unread { background: rgba(245, 158, 11, .07); }
.notice-icon {
  width: 34px; height: 34px; flex: 0 0 34px; border-radius: 10px;
  display: grid; place-items: center; color: var(--app-brand, #4f46e5);
  background: rgba(99, 102, 241, .1);
}
.notice-icon.todo { color: #d97706; background: rgba(245, 158, 11, .14); }
.todo-count-badge {
  display: inline-block; margin-left: 8px; padding: 1px 8px; border-radius: 10px;
  background: #fef3c7; color: #b45309; font-weight: 650;
}
.notice-main { flex: 1; min-width: 0; }
.notice-head { display: flex; gap: 8px; align-items: center; font-size: 14px; }
.notice-dot { width: 7px; height: 7px; border-radius: 50%; background: #ef4444; }
.notice-body { white-space: pre-line; font-size: 13px; color: var(--app-muted, #64748b); margin-top: 5px; }
.notice-meta { font-size: 12px; color: var(--app-muted, #94a3b8); margin-top: 6px; }
.notice-action { flex: 0 0 auto; }
</style>
