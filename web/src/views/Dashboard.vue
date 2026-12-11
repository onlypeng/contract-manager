<script setup>
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, session } from "../api";

const router = useRouter();
const loading = ref(false);
const data = ref(null);

const statusMeta = [
  { key: "draft", label: "草稿", icon: "EditPen", tone: "slate" },
  { key: "approving", label: "审批中", icon: "Hourglass", tone: "amber" },
  { key: "approved", label: "已通过", icon: "CircleCheck", tone: "sky" },
  { key: "signed", label: "已签署", icon: "DocumentChecked", tone: "indigo" },
  { key: "archived", label: "已归档", icon: "Box", tone: "green" },
  { key: "terminated", label: "已终止", icon: "CircleClose", tone: "rose" },
];

const counts = computed(() => data.value?.counts || {});
const perms = computed(() => session.meta?.permissions || {});

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/dashboard");
    data.value = response.data;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function openList(status) {
  router.push({ path: "/contracts", query: { status } });
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">工作台</h1>
        <div class="page-subtitle">数据范围：{{ data?.scope_label || "按当前账号权限" }}</div>
      </div>
      <div class="page-actions">
        <el-button v-if="perms.can_manage_groups" @click="router.push('/groups/summary')">
          <el-icon><DataAnalysis /></el-icon> 分组视图
        </el-button>
        <el-button v-if="perms.can_create_contract" type="primary" @click="router.push('/contracts/new')">
          <el-icon><Plus /></el-icon> 新建合同
        </el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div
        v-for="item in statusMeta"
        :key="item.key"
        class="stat-card"
        :class="`tone-${item.tone}`"
        @click="openList(item.key)"
      >
        <div class="stat-top">
          <div>
            <div class="stat-value">{{ counts[item.key] ?? 0 }}</div>
            <div class="stat-label">{{ item.label }}</div>
          </div>
          <div class="stat-icon"><el-icon><component :is="item.icon" /></el-icon></div>
        </div>
      </div>
    </div>

    <el-row :gutter="14">
      <el-col :xs="24" :lg="8">
        <div class="panel h100">
          <div class="panel-head">
            <span class="panel-title"><el-icon><AlarmClock /></el-icon>未来 30 天到期</span>
            <el-button link type="primary" @click="router.push('/contracts')">查看全部</el-button>
          </div>
          <div v-if="data?.due_soon?.length" class="feed">
            <div
              v-for="item in data.due_soon"
              :key="item.id"
              class="feed-item"
              @click="router.push(`/contracts/${item.id}`)"
            >
              <div class="feed-icon tone-amber"><el-icon><AlarmClock /></el-icon></div>
              <div class="feed-main">
                <div class="feed-date">{{ item.end_date }}</div>
                <div class="feed-title">{{ item.title }}</div>
                <div class="feed-meta">{{ item.contract_no }} · {{ item.counterparty }}</div>
              </div>
            </div>
          </div>
          <div v-else class="empty-state"><el-icon><Calendar /></el-icon>暂无未来 30 天到期的合同</div>
        </div>
      </el-col>

      <el-col :xs="24" :lg="8">
        <div class="panel h100">
          <div class="panel-head">
            <span class="panel-title"><el-icon><Inbox /></el-icon>我的待办</span>
            <el-button link type="primary" @click="router.push('/approvals')">去处理</el-button>
          </div>
          <div v-if="data?.todos?.length" class="feed">
            <div
              v-for="item in data.todos"
              :key="item.node_id"
              class="feed-item"
              @click="router.push(`/contracts/${item.contract_id}`)"
            >
              <div class="feed-icon"><el-icon><Stamp /></el-icon></div>
              <div class="feed-main">
                <div class="feed-date is-primary">{{ item.node_name }}</div>
                <div class="feed-title">{{ item.title }}</div>
                <div class="feed-meta">{{ item.contract_no }}</div>
              </div>
            </div>
          </div>
          <div v-else class="empty-state"><el-icon><CircleCheck /></el-icon>当前没有待办审批</div>
        </div>
      </el-col>

      <el-col :xs="24" :lg="8">
        <div class="panel h100">
          <div class="panel-head">
            <span class="panel-title"><el-icon><UploadFilled /></el-icon>待上传盖章件</span>
          </div>
          <div v-if="data?.pending_sealed?.length" class="feed">
            <div
              v-for="item in data.pending_sealed"
              :key="item.id"
              class="feed-item"
              @click="router.push(`/contracts/${item.id}`)"
            >
              <div class="feed-icon tone-rose"><el-icon><Document /></el-icon></div>
              <div class="feed-main">
                <div class="feed-title">{{ item.title }}</div>
                <div class="feed-meta">{{ item.contract_no }} · {{ item.counterparty }}</div>
              </div>
            </div>
          </div>
          <div v-else class="empty-state"><el-icon><DocumentChecked /></el-icon>没有待上传盖章件的合同</div>
        </div>
      </el-col>
    </el-row>
  </div>
</template>

<style scoped>
.h100 { height: 100%; }
.feed { padding: 4px 0; }
.feed-item {
  display: flex;
  gap: 11px;
  align-items: flex-start;
  padding: 11px 16px;
  cursor: pointer;
  border-bottom: 1px solid var(--app-line-soft);
  transition: background 0.15s ease;
}
.feed-item:last-child { border-bottom: 0; }
.feed-item:hover { background: #f8faff; }
.feed-icon {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  display: grid;
  place-items: center;
  flex: none;
  margin-top: 2px;
  background: var(--app-primary-soft);
  color: var(--app-primary);
  font-size: 14px;
}
.feed-icon.tone-amber { background: #fff7e6; color: #d97706; }
.feed-icon.tone-rose { background: #fff0f3; color: #e11d48; }
.feed-main { min-width: 0; }
.feed-title {
  font-weight: 650;
  font-size: 13px;
  color: var(--app-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.feed-meta { font-size: 11.5px; color: var(--app-muted); margin-top: 2px; }
.feed-date { font-size: 11px; font-weight: 700; color: #d97706; letter-spacing: 0.02em; }
.feed-date.is-primary { color: var(--app-primary); }
</style>
