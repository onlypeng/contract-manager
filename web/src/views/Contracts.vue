<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, download, session } from "../api";

const router = useRouter();
const route = useRoute();

const loading = ref(false);
const rows = ref([]);
const total = ref(0);
const totalPages = ref(1);
const page = ref(1);
const filterOpen = ref(false);

const meta = computed(() => session.meta || {});
const statuses = computed(() => meta.value.statuses || []);
const types = computed(() => meta.value.dicts?.contract_type || []);
const groups = computed(() => meta.value.groups || []);
const sorts = computed(() => meta.value.sorts || []);
const perms = computed(() => meta.value.permissions || {});

const filters = reactive({
  keyword: "",
  status: (route.query.status || "").toString(),
  source: "",
  group_name: "",
  contract_type: "",
  date_from: "",
  date_to: "",
  sort: "updated_desc",
});

const statusMap = computed(() =>
  Object.fromEntries(statuses.value.map((item) => [item.value, item.label]))
);
const typeMap = computed(() =>
  Object.fromEntries(types.value.map((item) => [item.value, item.label]))
);

const statusTag = {
  draft: "info",
  approving: "warning",
  approved: "primary",
  signed: "success",
  archived: "info",
  terminated: "danger",
};

const advancedCount = computed(() => {
  let count = 0;
  if (filters.source) count += 1;
  if (filters.group_name) count += 1;
  if (filters.contract_type) count += 1;
  if (filters.date_from) count += 1;
  if (filters.date_to) count += 1;
  if (filters.sort && filters.sort !== "updated_desc") count += 1;
  return count;
});

const chips = computed(() => {
  const list = [];
  if (filters.keyword) list.push({ key: "keyword", label: `关键词：${filters.keyword}` });
  if (filters.status) list.push({ key: "status", label: `状态：${statusMap.value[filters.status] || filters.status}` });
  if (filters.source) list.push({ key: "source", label: `来源：${filters.source === "external" ? "外部登记" : "系统内创建"}` });
  if (filters.group_name) list.push({ key: "group_name", label: `分组：${filters.group_name === "__none__" ? "未分组" : filters.group_name}` });
  if (filters.contract_type) list.push({ key: "contract_type", label: `类型：${typeMap.value[filters.contract_type] || filters.contract_type}` });
  if (filters.date_from) list.push({ key: "date_from", label: `到期 ≥ ${filters.date_from}` });
  if (filters.date_to) list.push({ key: "date_to", label: `到期 ≤ ${filters.date_to}` });
  if (filters.sort && filters.sort !== "updated_desc") {
    const item = sorts.value.find((s) => s.value === filters.sort);
    list.push({ key: "sort", label: `排序：${item?.label || filters.sort}` });
  }
  return list;
});

function params(extra = {}) {
  const query = { page: page.value, ...extra };
  Object.entries(filters).forEach(([key, value]) => {
    if (value && !(key === "sort" && value === "updated_desc")) query[key] = value;
  });
  return query;
}

async function load() {
  loading.value = true;
  try {
    const query = new URLSearchParams(params()).toString();
    const response = await api.get(`/contracts?${query}`);
    rows.value = response.data.items;
    total.value = response.data.total;
    totalPages.value = response.data.total_pages;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function applyFilters() {
  page.value = 1;
  filterOpen.value = false;
  load();
}

function resetFilters() {
  Object.assign(filters, {
    keyword: "",
    status: "",
    source: "",
    group_name: "",
    contract_type: "",
    date_from: "",
    date_to: "",
    sort: "updated_desc",
  });
  page.value = 1;
  load();
}

function removeChip(key) {
  filters[key] = key === "sort" ? "updated_desc" : "";
  page.value = 1;
  load();
}

function changePage(value) {
  page.value = value;
  load();
}

function exportExcel() {
  const query = new URLSearchParams(params({ page: 1 })).toString();
  download(`/contracts/export?${query}`);
}

onMounted(load);
</script>

<template>
  <div>
    <div class="page-heading">
      <div>
        <h1 class="page-title">合同台账</h1>
        <div class="page-subtitle">共 {{ total }} 条 · 按当前账号的数据权限范围展示</div>
      </div>
      <div class="page-actions">
        <el-button v-if="perms.can_create_contract" @click="router.push('/contracts/external/new')">
          <el-icon><Download /></el-icon> 外部登记
        </el-button>
        <el-button v-if="perms.can_create_contract" type="primary" @click="router.push('/contracts/new')">
          <el-icon><Plus /></el-icon> 新建合同
        </el-button>
        <el-button type="success" plain @click="exportExcel">
          <el-icon><Document /></el-icon> 导出
        </el-button>
      </div>
    </div>

    <div class="filter-bar">
      <el-input
        v-model="filters.keyword"
        placeholder="搜索合同编号 / 标题 / 相对方"
        clearable
        class="filter-search"
        @keyup.enter="applyFilters"
        @clear="applyFilters"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>

      <el-select v-model="filters.status" placeholder="全部状态" clearable class="filter-status" @change="applyFilters">
        <el-option v-for="item in statuses" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>

      <el-button type="primary" @click="applyFilters"><el-icon><Filter /></el-icon>筛选</el-button>

      <el-badge :value="advancedCount" :hidden="!advancedCount" type="primary">
        <el-button @click="filterOpen = true"><el-icon><Operation /></el-icon>高级筛选</el-button>
      </el-badge>

      <el-button v-if="chips.length" text @click="resetFilters">
        <el-icon><RefreshLeft /></el-icon>清空
      </el-button>
    </div>

    <div v-if="chips.length" class="chip-row">
      <span class="tool-hint">当前条件</span>
      <el-tag
        v-for="chip in chips"
        :key="chip.key"
        closable
        effect="light"
        @close="removeChip(chip.key)"
      >
        {{ chip.label }}
      </el-tag>
    </div>

    <div class="panel">
      <el-table v-loading="loading" :data="rows" stripe @row-dblclick="(row) => router.push(`/contracts/${row.id}`)">
        <el-table-column prop="contract_no" label="合同编号" width="160">
          <template #default="{ row }"><span class="mono">{{ row.contract_no }}</span></template>
        </el-table-column>
        <el-table-column prop="title" label="标题" min-width="180" show-overflow-tooltip>
          <template #default="{ row }"><strong>{{ row.title }}</strong></template>
        </el-table-column>
        <el-table-column label="来源" width="88">
          <template #default="{ row }">
            <el-tag :type="row.source === 'external' ? 'warning' : 'info'" size="small" effect="plain">
              {{ row.source === "external" ? "外部" : "内部" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="group_name" label="分组" width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ row.group_name || "-" }}</template>
        </el-table-column>
        <el-table-column prop="contract_type" label="类型" width="120" show-overflow-tooltip />
        <el-table-column prop="counterparty" label="相对方" min-width="150" show-overflow-tooltip />
        <el-table-column label="金额" width="130" align="right">
          <template #default="{ row }">
            <span class="num-strong">{{ row.amount != null ? Number(row.amount).toFixed(2) : "-" }}</span>
            <span class="tool-hint" v-if="row.amount != null"> {{ row.currency }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="owner_name" label="负责人" width="100" show-overflow-tooltip />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusTag[row.status] || 'info'" size="small">{{ statusMap[row.status] || row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="end_date" label="结束日期" width="112" />
        <el-table-column label="盖章件" width="86" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.sealed_count" type="success" size="small" effect="plain">
              <el-icon><Paperclip /></el-icon> {{ row.sealed_count }}
            </el-tag>
            <span v-else class="tool-hint">未上传</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="86" align="right" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push(`/contracts/${row.id}`)">详情</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty-state"><el-icon><Inbox /></el-icon>没有符合条件的合同，试试调整筛选条件</div>
        </template>
      </el-table>

      <div class="table-foot">
        <span class="tool-hint">共 {{ total }} 条 · 第 {{ page }} / {{ totalPages }} 页</span>
        <el-pagination
          layout="prev, pager, next"
          :current-page="page"
          :page-size="20"
          :total="total"
          @current-change="changePage"
        />
      </div>
    </div>

    <el-dialog v-model="filterOpen" title="高级筛选" width="620px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="合同来源">
              <el-select v-model="filters.source" clearable placeholder="全部来源">
                <el-option label="系统内创建" value="internal" />
                <el-option label="外部登记" value="external" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="分组">
              <el-select v-model="filters.group_name" clearable placeholder="全部分组">
                <el-option label="未分组" value="__none__" />
                <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.name" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="合同类型">
              <el-select v-model="filters.contract_type" clearable placeholder="全部类型">
                <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="结束日期从">
              <el-date-picker v-model="filters.date_from" type="date" value-format="YYYY-MM-DD" placeholder="开始" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="结束日期至">
              <el-date-picker v-model="filters.date_to" type="date" value-format="YYYY-MM-DD" placeholder="结束" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="排序方式">
              <el-select v-model="filters.sort">
                <el-option v-for="s in sorts" :key="s.value" :label="s.label" :value="s.value" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="resetFilters">清空条件</el-button>
        <el-button @click="filterOpen = false">取消</el-button>
        <el-button type="primary" @click="applyFilters">应用筛选</el-button>
      </template>
    </el-dialog>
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
.filter-search { flex: 1 1 280px; min-width: 200px; }
.filter-status { width: 150px; }
.chip-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }
.table-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-top: 1px solid var(--app-line-soft);
}
</style>
