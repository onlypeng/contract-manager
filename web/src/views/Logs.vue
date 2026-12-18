<script setup>
import { reactive, ref } from "vue";
import { api } from "../api";
import { useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";
import { useTablePagingConfig } from "../tablePaging";

const rows = ref([]);
const total = ref(0);
const page = ref(1);
const { pageSizes, defaultPageSize } = useTablePagingConfig();
const pageSize = ref(defaultPageSize.value);
const totalPages = ref(1);
const operators = ref([]);
const actions = ref([]);
const objectTypes = ref([]);

const filters = reactive({
  action: "",
  object_type: "",
  operator_id: null,
  date_from: "",
  date_to: "",
});
const dateRange = ref([]);

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const query = new URLSearchParams();
  query.set("page", page.value);
  query.set("page_size", pageSize.value);
  if (filters.action) query.set("action", filters.action);
  if (filters.object_type) query.set("object_type", filters.object_type);
  if (filters.operator_id) query.set("operator_id", filters.operator_id);
  if (dateRange.value?.length === 2) {
    query.set("date_from", dateRange.value[0]);
    query.set("date_to", dateRange.value[1]);
  }
  const response = await api.get(`/admin/logs?${query.toString()}`);
  if (isStale()) return;
  rows.value = response.data.items;
  total.value = response.data.total;
  totalPages.value = response.data.total_pages || 1;
  operators.value = response.data.operators;
  actions.value = response.data.actions;
  objectTypes.value = response.data.object_types;
});

function search() {
  page.value = 1;
  reload();
}

function reset() {
  Object.assign(filters, { action: "", object_type: "", operator_id: null, date_from: "", date_to: "" });
  dateRange.value = [];
  page.value = 1;
  reload();
}

function changePage(value) {
  page.value = value;
  reload();
}
</script>

<template>
  <div>
    <div class="filter-bar">
      <el-select v-model="filters.action" clearable placeholder="全部动作" style="width: 150px" @change="search">
        <el-option v-for="item in actions" :key="item" :label="item" :value="item" />
      </el-select>
      <el-select v-model="filters.object_type" clearable placeholder="全部对象" style="width: 150px" @change="search">
        <el-option v-for="item in objectTypes" :key="item" :label="item" :value="item" />
      </el-select>
      <el-select v-model="filters.operator_id" clearable filterable placeholder="全部操作人" style="width: 160px" @change="search">
        <el-option v-for="item in operators" :key="item.id" :label="item.display_name" :value="item.id" />
      </el-select>
      <el-date-picker
        v-model="dateRange"
        type="daterange"
        value-format="YYYY-MM-DD"
        start-placeholder="开始日期"
        end-placeholder="结束日期"
        style="width: 260px"
        @change="search"
      />
      <el-button type="primary" @click="search"><el-icon><Search /></el-icon>查询</el-button>
      <el-button @click="reset"><el-icon><RefreshLeft /></el-icon>重置</el-button>
      <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
    </div>

    <div class="panel">
      <DataTable
        v-model:page="page"
        v-model:page-size="pageSize"
        :data="rows"
        :loading="loading"
        :total="total"
        :page-sizes="pageSizes"
        size="small"
        empty-text="暂无日志"
        @change="reload"
      >
        <el-table-column prop="created_at" label="时间" width="170" />
        <el-table-column label="操作人" width="110">
          <template #default="{ row }">{{ row.operator_name || "系统" }}</template>
        </el-table-column>
        <el-table-column label="对象" width="110">
          <template #default="{ row }"><span class="mono">{{ row.object_type }}</span></template>
        </el-table-column>
        <el-table-column label="动作" width="120">
          <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.action }}</el-tag></template>
        </el-table-column>
        <el-table-column prop="detail" label="详情" min-width="280" show-overflow-tooltip>
          <template #default="{ row }">{{ row.detail || "-" }}</template>
        </el-table-column>
        <el-table-column prop="ip" label="IP" width="130">
          <template #default="{ row }"><span class="mono">{{ row.ip || "-" }}</span></template>
        </el-table-column>
      </DataTable>
    </div>
  </div>
</template>

<style scoped>
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 12px 14px;
  background: #fff;
  border: 1px solid var(--app-line);
  border-radius: 14px;
  box-shadow: var(--app-shadow);
  margin-bottom: 12px;
}
</style>
