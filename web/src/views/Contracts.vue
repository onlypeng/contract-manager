<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, download, session } from "../api";
import { useDebounced, useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";
import { useTablePagingConfig } from "../tablePaging";
import { isUnitOnlyMode } from "../pricing";

const router = useRouter();
const route = useRoute();

const rows = ref([]);
const tableRef = ref(null);
const selectedRows = ref([]);
const bulkBusy = ref(false);
const bulkGroupOpen = ref(false);
const bulkGroupName = ref("");
const bulkTagOpen = ref(false);
const bulkTagMode = ref("add");
const bulkTagValues = ref([]);
const bulkDeleteOpen = ref(false);
const bulkDeleteReason = ref("");
const bulkResultOpen = ref(false);
const bulkResult = ref(null);
const total = ref(0);
const totalPages = ref(1);
const page = ref(1);
const { pageSizes, defaultPageSize } = useTablePagingConfig();
const pageSize = ref(defaultPageSize.value);
const filterOpen = ref(false);

// Batch import state
const importOpen = ref(false);
const importFile = ref(null);
const importCsv = ref("");
const importBusy = ref(false);
const importPercent = ref(0);
const importResult = ref(null);

const meta = computed(() => session.meta || {});
const statuses = computed(() => meta.value.statuses || []);
const types = computed(() => meta.value.dicts?.contract_type || []);
const pricingLabels = computed(() =>
  Object.fromEntries((meta.value.dicts?.pricing_type || []).map((p) => [p.value, p.label]))
);
const tagOptions = computed(() => meta.value.tags || []);
const tagGroups = computed(() => {
  const map = new Map();
  for (const item of tagOptions.value) {
    const name = item.group || "";
    if (!map.has(name)) map.set(name, []);
    map.get(name).push(item);
  }
  return [...map.entries()]
    .sort((a, b) => (a[0] === "" ? 1 : 0) - (b[0] === "" ? 1 : 0) || a[0].localeCompare(b[0], "zh"))
    .map(([name, tags]) => ({ name, tags }));
});
const tagGroupOptions = computed(() =>
  [...new Set(tagOptions.value.map((item) => item.group).filter(Boolean))]
);
const groups = computed(() => meta.value.groups || []);
const sorts = computed(() => meta.value.sorts || []);
const perms = computed(() => meta.value.permissions || {});

// Source is the single dimension that distinguishes the three kinds of
// contracts: internal (system-created), external (counterparty-stamped
// approval) and signed (already-signed entry). Signed-specific summary and
// row actions live in this same ledger keyed off source/status.
const SOURCE_VALUES = ["internal", "external", "signed"];
const EXPIRY_VALUES = ["overdue", "within30", "31_90", "90plus"];
const EXPIRY_LABELS = {
  overdue: "已过期",
  within30: "30 天内到期",
  "31_90": "31-90 天内到期",
  "90plus": "90 天以上到期",
};
// Every filter the ledger accepts from the URL (workbench cards, deep links).
const FILTER_KEYS = [
  "keyword", "status", "source", "group_name", "contract_type", "tag",
  "tag_group", "pricing_type", "expiry", "fee_item", "fee_unit",
  "counterparty", "date_from", "date_to",
];

function normalizeQueryValue(key, raw) {
  const value = (raw ?? "").toString().trim();
  if (key === "source") return SOURCE_VALUES.includes(value) ? value : "";
  if (key === "expiry") return EXPIRY_VALUES.includes(value) ? value : "";
  return value;
}

// Pricing mode is multi-select: any subset of the three dictionary modes.
// Accepts `a,b` or repeated params; legacy composite tokens (payment/variable)
// from older links expand to their two member modes.
function parsePricingValues(raw) {
  const parts = Array.isArray(raw) ? raw : [raw];
  const out = [];
  const add = (value) => {
    const token = value.trim();
    if (!token) return;
    const expanded = token === "payment"
      ? ["fixed_total", "mixed"]
      : token === "variable"
        ? ["unit_price", "mixed"]
        : [token];
    for (const item of expanded) {
      if (!out.includes(item)) out.push(item);
    }
  };
  for (const part of parts) {
    for (const token of String(part ?? "").split(",")) add(token);
  }
  return out;
}

function filtersFromQuery(query = {}) {
  const out = {};
  for (const key of FILTER_KEYS) {
    if (key === "pricing_type") {
      out.pricing_type = parsePricingValues(query.pricing_type);
      continue;
    }
    const raw = key === "tag" ? (query.tag ?? query.waste_type) : query[key];
    out[key] = normalizeQueryValue(key, raw);
  }
  const sort = (query.sort ?? "").toString().trim();
  out.sort = sorts.value.some((s) => s.value === sort) ? sort : "updated_desc";
  return out;
}

const pricingOptions = computed(() => meta.value.dicts?.pricing_type || []);
const signedSummary = ref({ total: 0, active: 0, archived: 0, expiring: 0, amount_total: 0 });
const { isBusy, run: runRow } = useRowBusy();

const filters = reactive(filtersFromQuery(route.query));

const statusMap = computed(() =>
  Object.fromEntries(statuses.value.map((item) => [item.value, item.label]))
);
const typeMap = computed(() =>
  Object.fromEntries(types.value.map((item) => [item.value, item.label]))
);
const tagMap = computed(() =>
  Object.fromEntries(tagOptions.value.map((item) => [item.value, item.label]))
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
  if (filters.group_name) count += 1;
  if (filters.contract_type) count += 1;
  if (filters.tag) count += 1;
  if (filters.tag_group) count += 1;
  if (filters.pricing_type?.length) count += 1;
  if (filters.expiry) count += 1;
  if (filters.fee_item || filters.fee_unit) count += 1;
  if (filters.counterparty) count += 1;
  if (filters.date_from) count += 1;
  if (filters.date_to) count += 1;
  if (filters.sort && filters.sort !== "updated_desc") count += 1;
  return count;
});

const chips = computed(() => {
  const list = [];
  if (filters.keyword) list.push({ key: "keyword", label: `关键词：${filters.keyword}` });
  if (filters.status) list.push({ key: "status", label: `状态：${statusMap.value[filters.status] || filters.status}` });
  if (filters.source) list.push({
    key: "source",
    label: `来源：${{ internal: "系统内创建", external: "外部登记", signed: "已签录入" }[filters.source] || filters.source}`,
  });
  if (filters.group_name) list.push({ key: "group_name", label: `分组：${filters.group_name === "__none__" ? "未分组" : filters.group_name}` });
  if (filters.contract_type) list.push({ key: "contract_type", label: `类型：${typeMap.value[filters.contract_type] || filters.contract_type}` });
  if (filters.pricing_type?.length) list.push({
    key: "pricing_type",
    label: `计价：${filters.pricing_type.map((v) => pricingLabels.value[v] || v).join("、")}`,
  });
  if (filters.expiry) list.push({
    key: "expiry",
    label: `到期：${EXPIRY_LABELS[filters.expiry] || filters.expiry}`,
  });
  if (filters.counterparty) list.push({ key: "counterparty", label: `相对方：${filters.counterparty}` });
  if (filters.fee_item || filters.fee_unit) {
    const unit = filters.fee_unit ? `（${filters.fee_unit}）` : "";
    list.push({
      key: "fee_item",
      label: `处理费项目：${filters.fee_item || "任意项目"}${unit}`,
    });
  }
  if (filters.tag) {
    const tagLabel = filters.tag === "__none__" ? "未打标签" : (tagMap.value[filters.tag] || filters.tag);
    list.push({ key: "tag", label: `标签：${tagLabel}` });
  }
  if (filters.tag_group) list.push({ key: "tag_group", label: `合同分组：${filters.tag_group}` });
  if (filters.date_from) list.push({ key: "date_from", label: `到期 ≥ ${filters.date_from}` });
  if (filters.date_to) list.push({ key: "date_to", label: `到期 ≤ ${filters.date_to}` });
  if (filters.sort && filters.sort !== "updated_desc") {
    const item = sorts.value.find((s) => s.value === filters.sort);
    list.push({ key: "sort", label: `排序：${item?.label || filters.sort}` });
  }
  return list;
});

function params(extra = {}) {
  const query = { page: page.value, page_size: pageSize.value, ...extra };
  Object.entries(filters).forEach(([key, value]) => {
    if (Array.isArray(value)) {
      if (value.length) query[key] = value.join(",");
      return;
    }
    if (value && !(key === "sort" && value === "updated_desc")) query[key] = value;
  });
  return query;
}

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const query = new URLSearchParams(params()).toString();
  const response = await api.get(`/contracts?${query}`);
  if (isStale()) return;
  rows.value = response.data.items;
  total.value = response.data.total;
  totalPages.value = response.data.total_pages;
  if (filters.source === "signed") {
    try {
      const summaryResponse = await api.get("/contracts/signed/summary");
      if (!isStale()) signedSummary.value = summaryResponse.data || signedSummary.value;
    } catch (error) {
      // The overview strip is supplementary; keep the list even if it fails.
    }
  }
});

const debouncedSearch = useDebounced(() => {
  page.value = 1;
  reload();
}, 350);

function onKeywordInput() {
  debouncedSearch.run();
}

function applyFilters() {
  const fieldError = firstFieldError({
    keyword: filters.keyword, date_from: filters.date_from, date_to: filters.date_to,
  });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (filters.date_from && filters.date_to && filters.date_from > filters.date_to) {
    ElMessage.warning("开始日期不能晚于结束日期。"); return;
  }
  debouncedSearch.cancel();
  page.value = 1;
  filterOpen.value = false;
  syncQueryFromFilters();
  reload();
}

// ---- URL query ↔ filters ---------------------------------------------------
// The workbench jumps here with query conditions (status=…, pricing_type=…,
// expiry=…, fee_item=…, counterparty=…, tag=…); filters are also mirrored back
// into the URL so a deep link/tab restore reproduces the same list.
function queryFromFilters() {
  const query = {};
  for (const key of FILTER_KEYS) {
    if (key === "pricing_type") {
      if (filters.pricing_type?.length) query.pricing_type = filters.pricing_type.join(",");
      continue;
    }
    const value = (filters[key] ?? "").toString().trim();
    if (value) query[key] = value;
  }
  if (filters.sort && filters.sort !== "updated_desc") query.sort = filters.sort;
  return query;
}

function queryFromRoute() {
  const query = {};
  for (const key of FILTER_KEYS) {
    if (key === "pricing_type") {
      const values = parsePricingValues(route.query?.pricing_type);
      if (values.length) query.pricing_type = values.join(",");
      continue;
    }
    const raw = key === "tag" ? (route.query?.tag ?? route.query?.waste_type) : route.query?.[key];
    const value = normalizeQueryValue(key, raw);
    if (value) query[key] = value;
  }
  const sort = (route.query?.sort ?? "").toString().trim();
  if (sort && sort !== "updated_desc" && sorts.value.some((s) => s.value === sort)) {
    query.sort = sort;
  }
  return query;
}

function sameQuery(a, b) {
  const keysA = Object.keys(a);
  const keysB = Object.keys(b);
  return keysA.length === keysB.length && keysA.every((key) => a[key] === b[key]);
}

function sameFilterValue(a, b) {
  if (Array.isArray(a) || Array.isArray(b)) {
    const left = Array.isArray(a) ? a : [];
    const right = Array.isArray(b) ? b : [];
    return left.length === right.length && left.every((value, index) => value === right[index]);
  }
  return a === b;
}

function syncQueryFromFilters() {
  const next = queryFromFilters();
  if (sameQuery(next, queryFromRoute())) return;
  router.replace({ path: "/contracts", query: next });
}

function applyRouteQuery() {
  if (route.path !== "/contracts") return;
  const next = filtersFromQuery(route.query || {});
  let changed = false;
  for (const key of [...FILTER_KEYS, "sort"]) {
    if (!sameFilterValue(filters[key], next[key])) {
      filters[key] = Array.isArray(next[key]) ? [...next[key]] : next[key];
      changed = true;
    }
  }
  if (changed) {
    debouncedSearch.cancel();
    page.value = 1;
    reload();
  }
}

function onSourceChange() {
  page.value = 1;
  syncQueryFromFilters();
  reload();
}

function resetFilters() {
  Object.assign(filters, filtersFromQuery({}));
  page.value = 1;
  syncQueryFromFilters();
  reload();
}

function removeChip(key) {
  if (key === "fee_item") {
    filters.fee_item = "";
    filters.fee_unit = "";
  } else if (key === "sort") {
    filters.sort = "updated_desc";
  } else if (Array.isArray(filters[key])) {
    filters[key] = [];
  } else {
    filters[key] = "";
  }
  page.value = 1;
  syncQueryFromFilters();
  reload();
}

function formatAmount(value) {
  const num = Number(value || 0);
  return num.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function canSignedEdit(row) {
  return row.source === "signed" && row.status === "signed"
    && Boolean(perms.value.can_edit_contract);
}

function canSignedArchive(row) {
  return row.source === "signed" && row.status === "signed"
    && Boolean(perms.value.can_archive_contract);
}

async function archiveContract(row) {
  try {
    await ElMessageBox.confirm(
      `归档后「${row.title}」进入只读状态，文件与记录仍可查看。确定归档？`,
      "归档合同",
      { confirmButtonText: "归档", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "archive", async () => {
    try {
      const response = await api.post(`/contracts/${row.id}/archive`, {});
      ElMessage.success(response.message || "合同已归档。");
      row.status = "archived";
      refresh();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

const selectedIds = computed(() => selectedRows.value.map((row) => row.id));
const allSelectedArchivable = computed(() =>
  selectedRows.value.length > 0
  && selectedRows.value.every((row) => row.status === "signed")
);

function onSelectionChange(list) {
  selectedRows.value = list || [];
}

function clearSelection() {
  selectedRows.value = [];
  tableRef.value?.clearSelection?.();
}

async function runBulk(action, extra = {}) {
  if (!selectedIds.value.length) {
    ElMessage.warning("请先勾选要操作的合同");
    return;
  }
  bulkBusy.value = true;
  try {
    const response = await api.post("/contracts/bulk", {
      action,
      ids: selectedIds.value,
      ...extra,
    });
    const data = response.data || {};
    if ((data.failed || []).length) {
      bulkResult.value = {
        action,
        succeeded: data.succeeded ?? 0,
        failed: data.failed || [],
        message: response.message,
      };
      bulkResultOpen.value = true;
    } else {
      ElMessage.success(response.message || "批量操作完成。");
    }
    clearSelection();
    refresh();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    bulkBusy.value = false;
  }
}

async function bulkArchive() {
  const count = selectedIds.value.length;
  if (!count) return;
  const skipped = selectedRows.value.filter((row) => row.status !== "signed").length;
  const hint = `确定归档所选 ${count} 份合同？`
    + (skipped ? `其中 ${skipped} 份不是已签署状态，将被跳过。` : "");
  try {
    await ElMessageBox.confirm(hint, "批量归档", {
      confirmButtonText: "归档",
      cancelButtonText: "取消",
      type: "warning",
    });
  } catch (error) {
    return;
  }
  await runBulk("archive");
}

function openBulkGroup() {
  bulkGroupName.value = "";
  bulkGroupOpen.value = true;
}

async function submitBulkGroup() {
  bulkGroupOpen.value = false;
  await runBulk("set_group", { group_name: bulkGroupName.value || "__none__" });
}

function openBulkTags(mode) {
  bulkTagMode.value = mode;
  bulkTagValues.value = [];
  bulkTagOpen.value = true;
}

async function submitBulkTags() {
  if (!bulkTagValues.value.length) {
    ElMessage.warning("请选择标签");
    return;
  }
  const action = bulkTagMode.value === "add" ? "add_tags" : "remove_tags";
  bulkTagOpen.value = false;
  await runBulk(action, { tags: bulkTagValues.value });
}

function openBulkDelete() {
  bulkDeleteReason.value = "";
  bulkDeleteOpen.value = true;
}

async function submitBulkDelete() {
  const fieldError = firstFieldError({ reason: bulkDeleteReason.value }, { reason: "删除原因" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  try {
    await ElMessageBox.confirm(
      `确定删除所选 ${selectedIds.value.length} 份合同？删除后不再出现在台账中，操作会记入日志。`,
      "批量删除合同",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  const reason = bulkDeleteReason.value;
  bulkDeleteOpen.value = false;
  await runBulk("delete", { reason });
}

function exportSelected() {
  if (!selectedIds.value.length) {
    ElMessage.warning("请先勾选要导出的合同");
    return;
  }
  const ids = selectedIds.value.join(",");
  download(`/contracts/export?ids=${encodeURIComponent(ids)}`);
}

function exportExcel() {
  const query = new URLSearchParams(params({ page: 1 })).toString();
  download(`/contracts/export?${query}`);
}

function openImport() {
  importFile.value = null;
  importCsv.value = "";
  importResult.value = null;
  importOpen.value = true;
}

function downloadImportTemplate() {
  download("/contracts/import-template", "contract_import_template.xlsx");
}

function onImportFileChange(file) {
  importFile.value = file.raw || null;
}

function onImportFileRemove() {
  importFile.value = null;
}

async function submitImport() {
  const fieldError = firstFieldError({ importCsv: importCsv.value });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!importFile.value && !importCsv.value.trim()) {
    ElMessage.warning("请选择 .xlsx/.csv 文件，或在下方粘贴 CSV 内容。");
    return;
  }
  importBusy.value = true;
  importPercent.value = 0;
  try {
    let response;
    if (importFile.value) {
      const form = new FormData();
      form.append("file", importFile.value);
      response = await api.uploadWithProgress(
        "/contracts/batch-import", form, (p) => { importPercent.value = p; }
      );
    } else {
      response = await api.post("/contracts/batch-import", { csv: importCsv.value });
    }
    importResult.value = response.data;
    ElMessage.success(response.message);
    if (response.data.created > 0) refresh();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    importBusy.value = false;
    importPercent.value = 0;
  }
}

watch(
  () => route.fullPath,
  () => applyRouteQuery()
);

</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-actions">
        <el-button v-if="perms.can_create_contract" type="primary" @click="router.push('/contracts/new')">
          <el-icon><Plus /></el-icon> 新建内部合同
        </el-button>
        <el-button v-if="perms.can_external_contract" @click="router.push('/contracts/external/new')">
          <el-icon><Download /></el-icon> 新建外部合同
        </el-button>
        <el-button v-if="perms.can_signed_entry" @click="router.push('/signed-contracts/new')">
          <el-icon><DocumentChecked /></el-icon> 录入已签合同
        </el-button>
        <el-button v-if="perms.can_import_contracts" @click="openImport">
          <el-icon><Upload /></el-icon> 批量导入
        </el-button>
        <el-button v-if="perms.can_export_contracts" type="success" plain @click="exportExcel">
          <el-icon><Document /></el-icon> 批量导出
        </el-button>
      </div>
    </div>

    <div class="filter-bar">
      <el-input
        v-model="filters.keyword"
        placeholder="搜索合同编号 / 标题 / 相对方 / 正文内容"
        clearable
        class="filter-search"
        @input="onKeywordInput"
        @keyup.enter="applyFilters"
        @clear="applyFilters"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>

      <el-select v-model="filters.source" placeholder="全部来源" clearable class="filter-source" @change="onSourceChange">
        <el-option label="系统内创建" value="internal" />
        <el-option label="外部登记" value="external" />
        <el-option v-if="perms.menus?.signed_contracts" label="已签录入" value="signed" />
      </el-select>

      <el-select v-model="filters.status" placeholder="全部状态" clearable class="filter-status" @change="applyFilters">
        <el-option v-for="item in statuses" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>

      <el-button type="primary" @click="applyFilters"><el-icon><Filter /></el-icon>筛选</el-button>

      <el-badge :value="advancedCount" :hidden="!advancedCount" type="primary">
        <el-button @click="filterOpen = true"><el-icon><Operation /></el-icon>高级筛选</el-button>
      </el-badge>

      <el-button v-if="chips.length" text @click="resetFilters">
        <el-icon><RefreshLeft /></el-icon>重置
      </el-button>
      <el-button :loading="refreshing" title="刷新当前列表" @click="refresh">
        <el-icon><Refresh /></el-icon>刷新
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

    <!-- Signed-entry overview appears only while filtered to 来源=已签录入 -->
    <div v-if="filters.source === 'signed'" class="signed-stats">
      <div class="signed-stat">
        <div class="signed-stat-value">{{ signedSummary.total }}</div>
        <div class="signed-stat-label">已签录入总数</div>
      </div>
      <div class="signed-stat">
        <div class="signed-stat-value">{{ signedSummary.active }}</div>
        <div class="signed-stat-label">有效已签署</div>
      </div>
      <div class="signed-stat" :class="{ 'is-warn': signedSummary.expiring > 0 }">
        <div class="signed-stat-value">{{ signedSummary.expiring }}</div>
        <div class="signed-stat-label">30 天内到期</div>
      </div>
      <div class="signed-stat">
        <div class="signed-stat-value">{{ signedSummary.archived }}</div>
        <div class="signed-stat-label">已归档</div>
      </div>
      <div class="signed-stat is-wide">
        <div class="signed-stat-value">¥ {{ formatAmount(signedSummary.amount_total) }}</div>
        <div class="signed-stat-label">有效及归档合同金额合计</div>
      </div>
    </div>

    <div v-if="selectedRows.length" class="bulk-bar">
      <span class="bulk-count">已选 <strong>{{ selectedRows.length }}</strong> 项</span>
      <el-button
        v-if="perms.can_archive_contract"
        size="small"
        type="success"
        plain
        :loading="bulkBusy"
        @click="bulkArchive"
      >
        <el-icon><CircleCheck /></el-icon>批量归档
      </el-button>
      <el-button
        v-if="perms.can_edit_contract"
        size="small"
        plain
        :loading="bulkBusy"
        @click="openBulkGroup"
      >
        <el-icon><FolderOpened /></el-icon>批量设置分组
      </el-button>
      <el-button
        v-if="perms.can_edit_contract"
        size="small"
        plain
        :loading="bulkBusy"
        @click="openBulkTags('add')"
      >
        <el-icon><PriceTag /></el-icon>添加标签
      </el-button>
      <el-button
        v-if="perms.can_edit_contract"
        size="small"
        plain
        :loading="bulkBusy"
        @click="openBulkTags('remove')"
      >
        <el-icon><PriceTag /></el-icon>移除标签
      </el-button>
      <el-button
        v-if="perms.can_export_contracts"
        size="small"
        type="success"
        plain
        @click="exportSelected"
      >
        <el-icon><Document /></el-icon>导出所选
      </el-button>
      <el-button
        v-if="perms.can_delete_contract"
        size="small"
        type="danger"
        plain
        :loading="bulkBusy"
        @click="openBulkDelete"
      >
        <el-icon><Delete /></el-icon>批量删除
      </el-button>
      <el-button size="small" text @click="clearSelection">清空选择</el-button>
    </div>

    <div class="panel">
      <DataTable
        ref="tableRef"
        v-model:page="page"
        v-model:page-size="pageSize"
        :data="rows"
        :loading="loading"
        :total="total"
        :page-sizes="pageSizes"
        row-key="id"
        stripe
        @change="reload"
        @selection-change="onSelectionChange"
        @row-dblclick="(row) => router.push(`/contracts/${row.id}`)"
      >
        <el-table-column type="selection" width="46" fixed="left" reserve-selection />
        <el-table-column prop="contract_no" label="合同编号" width="160">
          <template #default="{ row }"><span class="mono">{{ row.contract_no }}</span></template>
        </el-table-column>
        <el-table-column prop="title" label="标题" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <strong>{{ row.title }}</strong>
            <el-tag v-if="row.renewed_from_id" size="small" type="primary" effect="plain" style="margin-left: 6px">续签</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="88">
          <template #default="{ row }">
            <el-tag v-if="row.source === 'external'" type="warning" size="small" effect="plain">外部</el-tag>
            <el-tag v-else-if="row.source === 'signed'" type="success" size="small" effect="plain">已签</el-tag>
            <el-tag v-else type="info" size="small" effect="plain">内部</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="group_name" label="分组" width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ row.group_name || "-" }}</template>
        </el-table-column>
        <el-table-column prop="contract_type" label="类型" width="120" show-overflow-tooltip />
        <el-table-column label="标签" min-width="150">
          <template #default="{ row }">
            <div v-if="(row.tag_labels || []).length" class="tag-cell">
              <el-tag
                v-for="label in row.tag_labels"
                :key="label"
                size="small"
                effect="plain"
              >{{ label }}</el-tag>
            </div>
            <span v-else class="tool-hint">-</span>
          </template>
        </el-table-column>
        <el-table-column prop="counterparty" label="相对方" min-width="150" show-overflow-tooltip />
        <el-table-column label="金额 / 计价" min-width="150" align="right">
          <template #default="{ row }">
            <span class="num-strong">{{ row.amount != null ? Number(row.amount).toFixed(2) : (isUnitOnlyMode(row.pricing_type) ? "按量" : "-") }}</span>
            <span class="tool-hint" v-if="row.amount != null"> {{ row.currency }}</span>
            <div v-if="row.pricing_type && row.pricing_type !== 'fixed_total'" class="tool-hint">
              {{ pricingLabels[row.pricing_type] || row.pricing_type }}
            </div>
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
        <el-table-column label="操作" width="176" align="right" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push(`/contracts/${row.id}`)">详情</el-button>
            <el-button
              v-if="canSignedEdit(row)"
              link
              type="primary"
              @click="router.push(`/contracts/${row.id}/edit`)"
            >
              编辑
            </el-button>
            <el-button
              v-if="canSignedArchive(row)"
              link
              type="success"
              :loading="isBusy(row, 'archive')"
              @click="archiveContract(row)"
            >
              归档
            </el-button>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty-state"><el-icon><Inbox /></el-icon>没有符合条件的合同，试试调整筛选条件</div>
        </template>
      </DataTable>
    </div>

    <el-dialog v-model="filterOpen" title="高级筛选" width="620px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="8">
            <el-form-item label="分组">
              <el-select v-model="filters.group_name" clearable placeholder="全部分组">
                <el-option label="未分组" value="__none__" />
                <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.name" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="8">
            <el-form-item label="合同类型">
              <el-select v-model="filters.contract_type" clearable placeholder="全部类型">
                <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="8">
            <el-form-item label="计价方式">
              <el-select
                v-model="filters.pricing_type"
                multiple
                collapse-tags
                collapse-tags-tooltip
                clearable
                placeholder="全部计价方式"
              >
                <el-option v-for="p in pricingOptions" :key="p.value" :label="p.label" :value="p.value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="8">
            <el-form-item label="到期范围">
              <el-select v-model="filters.expiry" clearable placeholder="全部到期状态">
                <el-option
                  v-for="(label, value) in EXPIRY_LABELS"
                  :key="value"
                  :label="label"
                  :value="value"
                />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="8">
            <el-form-item label="合同分组">
              <el-select v-model="filters.tag_group" clearable placeholder="全部合同分组">
                <el-option v-for="name in tagGroupOptions" :key="name" :label="name" :value="name" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="8">
            <el-form-item label="合同标签">
              <el-select v-model="filters.tag" clearable placeholder="全部标签">
                <el-option label="未打标签" value="__none__" />
                <el-option-group
                  v-for="grp in tagGroups"
                  :key="grp.name || '__none__'"
                  :label="grp.name || '未分组'"
                >
                  <el-option v-for="w in grp.tags" :key="w.value" :label="w.label" :value="w.value" />
                </el-option-group>
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="8">
            <el-form-item label="结束日期从">
              <el-date-picker v-model="filters.date_from" type="date" value-format="YYYY-MM-DD" placeholder="开始" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="8">
            <el-form-item label="结束日期至">
              <el-date-picker v-model="filters.date_to" type="date" value-format="YYYY-MM-DD" placeholder="结束" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="8">
            <el-form-item label="排序方式">
              <el-select v-model="filters.sort">
                <el-option v-for="s in sorts" :key="s.value" :label="s.label" :value="s.value" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="resetFilters">重置</el-button>
        <el-button @click="filterOpen = false">取消</el-button>
        <el-button type="primary" @click="applyFilters">应用筛选</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="importOpen" title="批量导入合同" width="680px">
      <div class="inline-note">批量导入说明 <HintTip content="上传 .xlsx / .csv，或粘贴带表头的 CSV 文本；每行独立校验，失败行不影响其他行。" /></div>
      <div class="import-actions">
        <el-button plain @click="downloadImportTemplate">
          <el-icon><Download /></el-icon> 下载导入模板
        </el-button>
        <span class="tool-hint">表头需包含「标题」「相对方」，其余列可选</span>
      </div>
      <el-upload
        drag
        :auto-upload="false"
        :limit="1"
        accept=".xlsx,.csv"
        :on-change="onImportFileChange"
        :on-remove="onImportFileRemove"
        style="margin-bottom: 12px"
      >
        <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        <div class="el-upload__text">将文件拖到此处，或<em>点击选择文件</em></div>
        <template #tip>
          <div class="el-upload__tip">支持 .xlsx / .csv（UTF-8），单次最多 500 条</div>
        </template>
      </el-upload>
      <div v-if="importBusy && importPercent > 0" class="upload-progress">
        <div class="upload-progress-label">正在上传 {{ importPercent }}%</div>
        <el-progress :percentage="importPercent" :stroke-width="16" :text-inside="true" />
      </div>
      <el-input
        v-model="importCsv"
        type="textarea"
        :rows="4"
        :disabled="!!importFile"
        placeholder="或粘贴 CSV 内容（第一行为表头），例如：&#10;标题,合同类型,相对方,金额,币种,开始日期,结束日期&#10;示例合同,技术服务,示例公司,10000,CNY,2026-01-01,2026-12-31"
      />

      <div v-if="importResult" class="import-result">
        <div class="import-summary">
          <el-tag type="info">共 {{ importResult.total }} 条</el-tag>
          <el-tag type="success">成功 {{ importResult.created }} 条</el-tag>
          <el-tag v-if="importResult.failed" type="danger">失败 {{ importResult.failed }} 条</el-tag>
        </div>
        <DataTable
          v-if="importResult.failed"
          :data="importResult.items.filter((item) => !item.ok)"
          :auto-height="false"
          :paginated="false"
          size="small"
          border
          max-height="260"
        >
          <el-table-column prop="row" label="行号" width="70" />
          <el-table-column prop="title" label="标题" min-width="130" show-overflow-tooltip />
          <el-table-column label="失败原因" min-width="240">
            <template #default="{ row }">{{ (row.errors || []).join("；") }}</template>
          </el-table-column>
        </DataTable>
      </div>

      <template #footer>
        <el-button @click="importOpen = false">关闭</el-button>
        <el-button type="primary" :loading="importBusy" @click="submitImport">确认导入</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="bulkGroupOpen" title="批量设置分组" width="460px">
      <p class="tool-hint" style="margin-top: 0">
        将为所选 {{ selectedRows.length }} 份合同统一设置分组（已归档或终止的合同会被跳过）。
      </p>
      <el-form label-position="top">
        <el-form-item label="分组">
          <el-select v-model="bulkGroupName" clearable placeholder="选择分组" style="width: 100%">
            <el-option label="未分组（清除分组）" value="__none__" />
            <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.name" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bulkGroupOpen = false">取消</el-button>
        <el-button type="primary" :loading="bulkBusy" @click="submitBulkGroup">确定</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="bulkTagOpen"
      :title="bulkTagMode === 'add' ? '批量添加标签' : '批量移除标签'"
      width="480px"
    >
      <p class="tool-hint" style="margin-top: 0">
        {{ bulkTagMode === "add"
          ? `为所选 ${selectedRows.length} 份合同追加以下标签（已有标签不受影响）。`
          : `从所选 ${selectedRows.length} 份合同中移除以下标签。` }}
      </p>
      <el-select
        v-model="bulkTagValues"
        multiple
        filterable
        collapse-tags
        collapse-tags-tooltip
        placeholder="选择标签（可多选）"
        style="width: 100%"
      >
        <el-option-group
          v-for="grp in tagGroups"
          :key="grp.name || '__none__'"
          :label="grp.name || '未分组'"
        >
          <el-option
            v-for="w in grp.tags"
            :key="w.value"
            :label="w.label"
            :value="w.value"
          />
        </el-option-group>
      </el-select>
      <template #footer>
        <el-button @click="bulkTagOpen = false">取消</el-button>
        <el-button type="primary" :loading="bulkBusy" @click="submitBulkTags">确定</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="bulkDeleteOpen" title="批量删除合同" width="480px">
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        style="margin-bottom: 14px"
        :title="`确定删除所选 ${selectedRows.length} 份合同？删除后不再出现在台账中，操作会记入日志。`"
      />
      <el-form label-position="top">
        <el-form-item label="删除原因">
          <el-input
            v-model="bulkDeleteReason"
            type="textarea"
            :rows="3"
            maxlength="500"
            show-word-limit
            placeholder="例如：误建 / 测试合同 / 重复录入"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bulkDeleteOpen = false">取消</el-button>
        <el-button type="danger" :loading="bulkBusy" @click="submitBulkDelete">确认删除</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="bulkResultOpen" title="批量操作结果" width="620px">
      <div class="tool-hint" style="margin-bottom: 10px">
        成功 {{ bulkResult?.succeeded ?? 0 }} 份，未处理 {{ (bulkResult?.failed || []).length }} 份
      </div>
      <DataTable :auto-height="false" :paginated="false" :data="bulkResult?.failed || []" size="small" empty-text="全部成功">
        <el-table-column label="合同" min-width="200">
          <template #default="{ row }">
            <strong>{{ row.contract_no || "—" }}</strong>
            <span class="tool-hint"> {{ row.title }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="message" label="未处理原因" min-width="220" />
      </DataTable>
      <template #footer>
        <el-button type="primary" @click="bulkResultOpen = false">知道了</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.upload-progress { margin: 6px 0 12px; }
.upload-progress-label { font-size: 12px; color: var(--app-muted); margin-bottom: 6px; }
.bulk-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  margin-bottom: 10px;
  border: 1px solid #dbeafe;
  border-radius: 8px;
  background: #eff6ff;
}
.bulk-count { font-size: 13px; color: #1e40af; margin-right: 4px; }
.bulk-count strong { font-size: 14px; }
.filter-source { width: 145px; }
.signed-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}
.signed-stat {
  background: #fff;
  border: 1px solid var(--app-line);
  border-radius: 14px;
  box-shadow: var(--app-shadow);
  padding: 12px 14px 10px;
  border-top: 3px solid #10b981;
}
.signed-stat.is-warn { border-top-color: #f59e0b; }
.signed-stat.is-wide { grid-column: span 2; }
.signed-stat-value { font-size: 20px; font-weight: 760; letter-spacing: -0.02em; line-height: 1.2; }
.signed-stat-label { font-size: 12px; color: var(--app-muted); font-weight: 600; margin-top: 3px; }
@media (max-width: 640px) {
  .signed-stat.is-wide { grid-column: span 1; }
}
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
.import-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}
.import-result {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px dashed var(--app-line);
}
.import-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}
.tag-cell { display: flex; flex-wrap: wrap; gap: 4px; }
</style>
