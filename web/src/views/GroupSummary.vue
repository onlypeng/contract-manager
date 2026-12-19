<script setup>
import { computed, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { api, session } from "../api";
import { useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const router = useRouter();
const items = ref([]);
const tableRef = ref(null);
const filters = reactive({ keyword: "", status: "", hasContracts: "" });
const canTagSummary = computed(() => Boolean(
  session.meta?.permissions?.menus?.contracts
  || session.meta?.permissions?.menus?.contract_tags
));
const hasFilters = computed(() =>
  Boolean(filters.keyword.trim() || filters.status || filters.hasContracts)
);
const filteredItems = computed(() => {
  const keyword = filters.keyword.trim().toLowerCase();
  return items.value.filter((item) => {
    if (filters.status === "active" && item.is_active === false) return false;
    if (filters.status === "inactive" && item.is_active !== false) return false;
    if (filters.hasContracts === "yes" && !(item.total_count > 0)) return false;
    if (filters.hasContracts === "no" && item.total_count > 0) return false;
    if (!keyword) return true;
    return [item.group_label, item.description]
      .some((value) => String(value || "").toLowerCase().includes(keyword));
  });
});
watch(
  () => [filters.keyword, filters.status, filters.hasContracts],
  () => tableRef.value?.resetPage()
);
function resetSummaryFilters() {
  filters.keyword = "";
  filters.status = "";
  filters.hasContracts = "";
}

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

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/contracts/group-summary");
  if (isStale()) return;
  items.value = response.data.items;
});

function openGroup(item) {
  if (item.group_label === "未分组") {
    router.push({ path: "/contracts", query: { group_name: "__none__" } });
  } else {
    router.push({ path: "/contracts", query: { group_name: item.group_label } });
  }
}

</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-actions">
        <el-button @click="router.push('/')"><el-icon><Back /></el-icon>工作台</el-button>
        <el-button v-if="canTagSummary" @click="router.push('/tags/summary')">
          <el-icon><CollectionTag /></el-icon>标签视图
        </el-button>
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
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
      <div class="summary-filters">
        <el-input
          v-model="filters.keyword"
          placeholder="搜索分组名称 / 说明"
          clearable
          style="width: 240px"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="filters.status" clearable placeholder="全部状态" style="width: 130px">
          <el-option label="启用" value="active" />
          <el-option label="停用" value="inactive" />
        </el-select>
        <el-select v-model="filters.hasContracts" clearable placeholder="全部合同情况" style="width: 160px">
          <el-option label="有合同" value="yes" />
          <el-option label="暂无合同" value="no" />
        </el-select>
        <el-button v-if="hasFilters" text @click="resetSummaryFilters">
          <el-icon><RefreshLeft /></el-icon>重置
        </el-button>
        <span class="tool-hint summary-count">共 {{ filteredItems.length }} / {{ items.length }} 个分组</span>
      </div>
      <DataTable ref="tableRef" :loading="loading" :data="filteredItems" empty-text="没有符合条件的分组" @row-click="openGroup">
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
      </DataTable>
    </div>
  </div>
</template>

<style scoped>
.summary-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--app-line-soft);
}
.summary-count { margin-left: auto; }
</style>
