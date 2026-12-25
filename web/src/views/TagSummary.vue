<script setup>
import { computed, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api } from "../api";
import { usePermissions } from "../permissions";
import { useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const route = useRoute();
const router = useRouter();
const items = ref([]);
const tableRef = ref(null);
const { isBusy, run: runRow } = useRowBusy();
const renewalOptions = [
  { value: "expired", label: "已到期需续签" },
  { value: "expiring", label: "即将到期" },
  { value: "pending", label: "续签办理中" },
  { value: "active", label: "有效 / 已续签 / 已换公司" },
  { value: "no_end_date", label: "未设到期日" },
  { value: "not_required", label: "无需续签" },
  { value: "none", label: "未打标签 / 无状态" },
];
const RENEWAL_VALUES = new Set(renewalOptions.map((option) => option.value));

// URL query <-> filter bridge so workbench cards (and deep links) can open the
// tag view already filtered. `renewal` is multi-valued (comma separated) and
// keeps `attention` as an alias for expired + expiring.
function normalizeRenewal(raw) {
  const parts = Array.isArray(raw) ? raw : String(raw ?? "").split(",");
  const out = [];
  for (const part of parts) {
    const token = String(part || "").trim();
    if (!token) continue;
    const expanded = token === "attention" ? ["expired", "expiring"] : [token];
    for (const value of expanded) {
      if (RENEWAL_VALUES.has(value) && !out.includes(value)) out.push(value);
    }
  }
  return out;
}
function filtersFromQuery(query = {}) {
  const raw = query || {};
  return {
    keyword: String(raw.keyword ?? "").trim(),
    group: String(raw.group ?? "").trim(),
    renewal: normalizeRenewal(raw.renewal),
  };
}
function queryFromFilters() {
  const query = {};
  if (filters.keyword.trim()) query.keyword = filters.keyword.trim();
  if (filters.group) query.group = filters.group;
  if (filters.renewal.length) query.renewal = filters.renewal.join(",");
  return query;
}
function queryFromRoute() {
  const parsed = filtersFromQuery(route.query || {});
  const query = {};
  if (parsed.keyword) query.keyword = parsed.keyword;
  if (parsed.group) query.group = parsed.group;
  if (parsed.renewal.length) query.renewal = parsed.renewal.join(",");
  return query;
}
function sameQuery(a, b) {
  const keysA = Object.keys(a);
  const keysB = Object.keys(b);
  return keysA.length === keysB.length && keysA.every((key) => a[key] === b[key]);
}
const initialFilters = filtersFromQuery(route.query || {});
const filters = reactive({
  keyword: initialFilters.keyword,
  group: initialFilters.group,
  renewal: initialFilters.renewal,
});
const totals = ref({
  tag_count: 0,
  total_count: 0,
  tagged_count: 0,
  untagged_count: 0,
  due_count: 0,
  renewal_expired_count: 0,
  renewal_expiring_count: 0,
  renewal_alert_count: 0,
  amount_sum: 0,
});
const { can } = usePermissions();
const canRenew = computed(() => can("contract:renew"));
const canManageTags = computed(() => can("tag:manage"));
const canGroupSummary = computed(() => can("group:read"));
const groupOptions = computed(() =>
  [...new Set(items.value.map((item) => item.group_name || "").filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, "zh"))
);
const hasFilters = computed(() =>
  Boolean(filters.keyword.trim() || filters.group || filters.renewal.length)
);
const filteredItems = computed(() => {
  const keyword = filters.keyword.trim().toLowerCase();
  return items.value.filter((item) => {
    if (filters.group === "__none__") {
      if (item.group_name) return false;
    } else if (filters.group && (item.group_name || "") !== filters.group) {
      return false;
    }
    if (filters.renewal.length) {
      const status = item.renewal_status || "none";
      if (!filters.renewal.includes(status)) return false;
    }
    if (!keyword) return true;
    return [
      item.tag_label,
      item.description,
      item.group_name,
      item.latest_contract_no,
      item.latest_counterparty,
      item.latest_contract_title,
    ].some((value) => String(value || "").toLowerCase().includes(keyword));
  });
});
function syncQueryFromFilters() {
  if (route.path !== "/tags/summary") return;
  const next = queryFromFilters();
  if (!sameQuery(next, queryFromRoute())) {
    router.replace({ path: "/tags/summary", query: next });
  }
}
function applyRouteQuery() {
  if (route.path !== "/tags/summary") return;
  const next = filtersFromQuery(route.query || {});
  if (
    next.keyword === filters.keyword
    && next.group === filters.group
    && next.renewal.join(",") === filters.renewal.join(",")
  ) {
    return;
  }
  filters.keyword = next.keyword;
  filters.group = next.group;
  filters.renewal = next.renewal;
}
watch(
  () => [filters.keyword, filters.group, filters.renewal.join(",")],
  () => {
    tableRef.value?.resetPage();
    syncQueryFromFilters();
  }
);
watch(() => route.fullPath, () => applyRouteQuery());
function resetSummaryFilters() {
  filters.keyword = "";
  filters.group = "";
  filters.renewal = [];
}
function openGroupSummary() {
  const query = filters.group && filters.group !== "__none__"
    ? { keyword: filters.group }
    : {};
  router.push({ path: "/groups/summary", query });
}
const renewalTone = {
  active: "success",
  expiring: "warning",
  expired: "danger",
  pending: "primary",
  no_end_date: "info",
  not_required: "info",
  none: "info",
};

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/contracts/tag-summary");
  if (isStale()) return;
  const data = response.data || {};
  items.value = data.items || [];
  totals.value = data.totals || totals.value;
});

function openTag(item) {
  if (item.untagged) {
    router.push({ path: "/contracts", query: { tag: "__none__" } });
  } else {
    router.push({ path: "/contracts", query: { tag: item.tag } });
  }
}

function openRenew(item) {
  if (!item.latest_contract_id) return;
  router.push(`/contracts/${item.latest_contract_id}/renew`);
}

async function toggleRenewal(row) {
  if (!row?.tag_id) return;
  await runRow(row, "renewal", async () => {
    try {
      const response = await api.post(`/tags/${row.tag_id}/renewal`, {
        renewal_enabled: !row.renewal_enabled,
      });
      ElMessage.success(response.message);
      refresh();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}
</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">标签视图</div>
        <div class="page-heading-sub">按标签跟踪合同续签状态与历史版本</div>
      </div>
      <div class="page-actions">
        <el-button @click="router.push('/')"><el-icon><Back /></el-icon>工作台</el-button>
        <el-button v-if="canGroupSummary" @click="openGroupSummary">
          <el-icon><DataAnalysis /></el-icon>分组视图
        </el-button>
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.tag_count }}</div><div class="stat-label">启用标签</div></div>
          <div class="stat-icon"><el-icon><CollectionTag /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-sky">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.total_count }}</div><div class="stat-label">合同总数</div></div>
          <div class="stat-icon"><el-icon><FolderOpened /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-amber">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.due_count }}</div><div class="stat-label">30 天内到期</div></div>
          <div class="stat-icon"><el-icon><AlarmClock /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-rose">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.renewal_alert_count || 0 }}</div><div class="stat-label">需续签标签</div></div>
          <div class="stat-icon"><el-icon><RefreshRight /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-green">
        <div class="stat-top">
          <div><div class="stat-value">{{ Number(totals.amount_sum || 0).toFixed(2) }}</div><div class="stat-label">金额合计</div></div>
          <div class="stat-icon"><el-icon><Money /></el-icon></div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><CollectionTag /></el-icon>标签明细</span>
        <span class="tool-hint">点击行查看该标签下的合同；续签状态按标签下最近到期的未终止合同自动判断，续签或更换公司后新合同沿用同一标签即可更新；单次设备维修/单次技术支持等一次性合同可在「标签维护」或行尾「关闭提醒」设为无需续签</span>
      </div>
      <div class="summary-filters">
        <el-input
          v-model="filters.keyword"
          placeholder="搜索标签 / 说明 / 分组 / 最新合同"
          clearable
          style="width: 260px"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="filters.group" clearable placeholder="全部分组" style="width: 150px">
          <el-option label="未分组" value="__none__" />
          <el-option v-for="name in groupOptions" :key="name" :label="name" :value="name" />
        </el-select>
        <el-select
          v-model="filters.renewal"
          multiple
          collapse-tags
          collapse-tags-tooltip
          clearable
          placeholder="全部续签状态"
          style="width: 230px"
        >
          <el-option v-for="opt in renewalOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
        </el-select>
        <el-button v-if="hasFilters" text @click="resetSummaryFilters">
          <el-icon><RefreshLeft /></el-icon>重置
        </el-button>
        <span class="tool-hint summary-count">共 {{ filteredItems.length }} / {{ items.length }} 个标签</span>
      </div>
      <DataTable ref="tableRef" :loading="loading" :data="filteredItems" empty-text="没有符合条件的标签" @row-click="openTag">
        <el-table-column prop="tag_label" label="标签" min-width="200">
          <template #default="{ row }">
            <strong>{{ row.tag_label }}</strong>
            <el-tag v-if="row.is_active === false" size="small" type="info" style="margin-left: 8px">已停用</el-tag>
            <el-tag v-if="row.group_name" size="small" type="info" effect="plain" style="margin-left: 8px">{{ row.group_name }}</el-tag>
            <div v-if="row.description" class="tool-hint">{{ row.description }}</div>
          </template>
        </el-table-column>
        <el-table-column label="续签状态" min-width="280">
          <template #default="{ row }">
            <template v-if="row.renewal_status && row.renewal_status !== 'none'">
              <el-tag :type="renewalTone[row.renewal_status] || 'info'" size="small" effect="light">
                {{ row.renewal_label }}
              </el-tag>
              <div class="tool-hint" style="margin-top: 4px">{{ row.renewal_hint }}</div>
              <div v-if="row.latest_contract_no" class="tool-hint">
                {{ row.latest_contract_no }} · {{ row.latest_counterparty }}
              </div>
            </template>
            <span v-else class="tool-hint">{{ row.renewal_hint || "—" }}</span>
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
        <el-table-column label="" width="210" align="right">
          <template #default="{ row }">
            <el-button
              v-if="canRenew && row.latest_contract_id && (row.renewal_status === 'expired' || row.renewal_status === 'expiring')"
              link
              type="warning"
              @click.stop="openRenew(row)"
            >续签</el-button>
            <el-button
              v-if="canManageTags && row.tag_id && row.renewal_status !== 'none'"
              link
              :type="row.renewal_enabled ? 'info' : 'primary'"
              :loading="isBusy(row, 'renewal')"
              :disabled="isBusy(row)"
              @click.stop="toggleRenewal(row)"
            >{{ row.renewal_enabled ? "关闭提醒" : "开启提醒" }}</el-button>
            <el-button link type="primary" @click.stop="openTag(row)">查看</el-button>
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
