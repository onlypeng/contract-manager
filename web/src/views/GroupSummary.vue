<script setup>
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, session } from "../api";

const router = useRouter();
const loading = ref(false);
const items = ref([]);

const totals = computed(() =>
  items.value.reduce(
    (acc, item) => ({
      total: acc.total + (item.total_count || 0),
      active: acc.active + (item.active_count || 0),
      due: acc.due + (item.due_count || 0),
      amount: acc.amount + Number(item.amount_sum || 0),
    }),
    { total: 0, active: 0, due: 0, amount: 0 }
  )
);

const canManage = computed(() => session.meta?.permissions?.can_manage_groups);

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/contracts/group-summary");
    items.value = response.data.items;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function openGroup(item) {
  if (item.group_label === "未分组") {
    router.push({ path: "/contracts", query: { group_name: "__none__" } });
  } else {
    router.push({ path: "/contracts", query: { group_name: item.group_label } });
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">分组汇总</h1>
        <div class="page-subtitle">分组统计分析 · 按分组聚合合同数量、金额与 30 天内到期情况</div>
      </div>
      <div class="page-actions">
        <el-button v-if="canManage" @click="router.push('/groups')"><el-icon><Setting /></el-icon>分组维护</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.total }}</div><div class="stat-label">合同总数</div></div>
          <div class="stat-icon"><el-icon><FolderOpened /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-sky">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.active }}</div><div class="stat-label">进行中</div></div>
          <div class="stat-icon"><el-icon><Loading /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-amber">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.due }}</div><div class="stat-label">30 天内到期</div></div>
          <div class="stat-icon"><el-icon><AlarmClock /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-green">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.amount.toFixed(2) }}</div><div class="stat-label">金额合计</div></div>
          <div class="stat-icon"><el-icon><Money /></el-icon></div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><DataAnalysis /></el-icon>分组明细</span>
        <span class="tool-hint">点击行查看该分组的合同</span>
      </div>
      <el-table :data="items" empty-text="暂无分组" @row-click="openGroup">
        <el-table-column prop="group_label" label="分组" min-width="180">
          <template #default="{ row }">
            <strong>{{ row.group_label }}</strong>
            <el-tag v-if="row.is_active === 0" size="small" type="info" style="margin-left: 8px">已停用</el-tag>
            <div v-if="row.description" class="tool-hint">{{ row.description }}</div>
          </template>
        </el-table-column>
        <el-table-column label="合同总数" width="110" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.total_count }}</span></template>
        </el-table-column>
        <el-table-column label="进行中" width="100" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.active_count || 0 }}</span></template>
        </el-table-column>
        <el-table-column label="30 天内到期" width="120" align="right">
          <template #default="{ row }">
            <el-tag v-if="row.due_count" type="warning" size="small">{{ row.due_count }}</el-tag>
            <span v-else class="tool-hint">0</span>
          </template>
        </el-table-column>
        <el-table-column label="外部合同" width="110" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.external_count || 0 }}</span></template>
        </el-table-column>
        <el-table-column label="金额合计" width="150" align="right">
          <template #default="{ row }"><span class="num-strong">{{ Number(row.amount_sum || 0).toFixed(2) }}</span></template>
        </el-table-column>
        <el-table-column label="" width="80" align="right">
          <template #default>
            <el-button link type="primary">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>
