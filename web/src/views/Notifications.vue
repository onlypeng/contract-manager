<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api } from "../api";

const router = useRouter();
const loading = ref(false);
const busy = ref(false);
const items = ref([]);
const unreadCount = ref(0);
const query = reactive({ keyword: "", unreadOnly: false });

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

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/notifications");
    items.value = response.data.items || [];
    unreadCount.value = response.data.unread_count || 0;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function markRead(row) {
  if (row.is_read) return;
  try {
    await api.post(`/notifications/${row.id}/read`, {});
    row.is_read = 1;
    row.read_at = new Date().toISOString().slice(0, 19).replace("T", " ");
    unreadCount.value = Math.max(0, unreadCount.value - 1);
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function markAll() {
  busy.value = true;
  try {
    const response = await api.post("/notifications/read-all", {});
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    busy.value = false;
  }
}

function openContract(row) {
  if (row.contract_id) router.push(`/contracts/${row.contract_id}`);
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">通知中心</h1>
        <div class="page-subtitle">审批完成等事项的个人消息 · 未读 {{ unreadCount }} 条</div>
      </div>
      <div class="page-actions">
        <el-button :loading="busy" :disabled="!unreadCount" @click="markAll">
          <el-icon><CircleCheck /></el-icon>全部标为已读
        </el-button>
        <el-button @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Bell /></el-icon>我的通知</span>
        <div class="notice-tools">
          <el-input v-model="query.keyword" clearable placeholder="搜索标题 / 内容 / 合同编号" style="width: 260px" />
          <el-checkbox v-model="query.unreadOnly">只看未读</el-checkbox>
        </div>
      </div>

      <div v-if="filtered.length" class="notice-list">
        <div
          v-for="item in filtered"
          :key="item.id"
          class="notice-row"
          :class="{ unread: !item.is_read }"
          @click="markRead(item)"
        >
          <div class="notice-icon">
            <el-icon><Message /></el-icon>
          </div>
          <div class="notice-main">
            <div class="notice-head">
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
            <el-button v-if="item.contract_id" link type="primary" @click.stop="openContract(item)">查看合同</el-button>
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
.notice-icon {
  width: 34px; height: 34px; flex: 0 0 34px; border-radius: 10px;
  display: grid; place-items: center; color: var(--app-brand, #4f46e5);
  background: rgba(99, 102, 241, .1);
}
.notice-main { flex: 1; min-width: 0; }
.notice-head { display: flex; gap: 8px; align-items: center; font-size: 14px; }
.notice-dot { width: 7px; height: 7px; border-radius: 50%; background: #ef4444; }
.notice-body { white-space: pre-line; font-size: 13px; color: var(--app-muted, #64748b); margin-top: 5px; }
.notice-meta { font-size: 12px; color: var(--app-muted, #94a3b8); margin-top: 6px; }
.notice-action { flex: 0 0 auto; }
</style>
