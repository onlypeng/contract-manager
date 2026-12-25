<script setup>
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api } from "../api";
import { usePermissions } from "../permissions";
import { useDataRefresh } from "../asyncTable";
import { todoEmpty } from "../noticeText";
import { isReceivableMode, usesFeeItems } from "../pricing";

const router = useRouter();
const loading = ref(false);
const data = ref(null);
const stats = ref(null);
const chartColors = ["#4f46e5", "#0ea5e9", "#10b981", "#f59e0b", "#8b5cf6", "#ec4899", "#64748b", "#14b8a6"];
const statusColors = {
  draft: "#94a3b8", approving: "#f59e0b", approved: "#0ea5e9",
  signed: "#4f46e5", archived: "#10b981", terminated: "#e11d48",
};
const statusName = Object.fromEntries(
  [
    ["draft", "草稿"], ["approving", "审批中"], ["approved", "已通过"],
    ["signed", "已签署"], ["archived", "已归档"], ["terminated", "已终止"],
  ]
);

const statusMeta = [
  { key: "draft", label: "草稿", icon: "EditPen", tone: "slate" },
  { key: "approving", label: "审批中", icon: "Hourglass", tone: "amber" },
  { key: "approved", label: "已通过", icon: "CircleCheck", tone: "sky" },
  { key: "signed", label: "已签署", icon: "DocumentChecked", tone: "indigo" },
  { key: "archived", label: "已归档", icon: "Box", tone: "green" },
  { key: "terminated", label: "已终止", icon: "CircleClose", tone: "rose" },
];

const counts = computed(() => data.value?.counts || {});
const { can } = usePermissions();

const statusSlices = computed(() => {
  const rows = stats.value?.by_status || [];
  const total = rows.reduce((sum, r) => sum + r.count, 0) || 0;
  let acc = 0;
  return rows.filter((r) => r.count > 0).map((r) => {
    const start = acc;
    const pct = total ? (r.count / total) * 100 : 0;
    acc += pct;
    return {
      key: r.key,
      label: statusName[r.key] || r.key,
      count: r.count,
      color: statusColors[r.key] || "#94a3b8",
      start,
      end: acc,
    };
  });
});
const donutGradient = computed(() => {
  if (!statusSlices.value.length) return "conic-gradient(#e5eaf2 0 100%)";
  return `conic-gradient(${statusSlices.value.map(
    (s) => `${s.color} ${s.start}% ${s.end}%`
  ).join(", ")})`;
});
const maxAmount = computed(() =>
  Math.max(1, ...(stats.value?.by_month || []).map((r) => r.amount || 0))
);
const maxBarValue = (rows, key = "amount") =>
  Math.max(1, ...(rows || []).map((r) => r[key] || 0));

// ---- 计价方式（六模式：付款/收款各含固定金额、按量、固定+按量）------------
const pricingColors = {
  fixed_total: "#4f46e5",
  unit_price: "#0ea5e9",
  mixed: "#8b5cf6",
  receivable_fixed: "#059669",
  receivable_unit: "#10b981",
  receivable_mixed: "#14b8a6",
};
const pricingRows = computed(() => stats.value?.by_pricing || []);
const pricingSlices = computed(() => {
  const rows = pricingRows.value.filter((r) => (r.count || 0) > 0);
  const total = rows.reduce((sum, r) => sum + r.count, 0) || 0;
  let acc = 0;
  return rows.map((r) => {
    const start = acc;
    const pct = total ? (r.count / total) * 100 : 0;
    acc += pct;
    return {
      key: r.key,
      label: r.label || r.key,
      count: r.count,
      color: pricingColors[r.key] || "#94a3b8",
      start,
      end: acc,
    };
  });
});
const pricingGradient = computed(() => {
  if (!pricingSlices.value.length) return "conic-gradient(#e5eaf2 0 100%)";
  return `conic-gradient(${pricingSlices.value
    .map((s) => `${s.color} ${s.start}% ${s.end}%`)
    .join(", ")})`;
});
const variableContracts = computed(() =>
  pricingRows.value
    .filter((r) => usesFeeItems(r.key))
    .reduce((sum, r) => sum + (r.count || 0), 0)
);
const paymentAmount = computed(() =>
  pricingRows.value.reduce(
    (sum, r) => sum + (isReceivableMode(r.key) ? 0 : Number(r.amount || 0)), 0
  )
);
const receivableAmount = computed(() =>
  pricingRows.value.reduce(
    (sum, r) => sum + (isReceivableMode(r.key) ? Number(r.amount || 0) : 0), 0
  )
);
const feeStats = computed(() => stats.value?.fee_stats || {});
const feeProjects = computed(() => stats.value?.fee_projects || []);

// ---- 标签续签提醒 / 最近更新 ----------------------------------------------
const renewalAlerts = computed(() => data.value?.tag_renewals || []);
const renewalCounts = computed(() => data.value?.renewal_counts || {});
const renewalAlertCount = computed(
  () => (renewalCounts.value.expired || 0) + (renewalCounts.value.expiring || 0)
);
const recentContracts = computed(() => data.value?.recent || []);
const renewalTone = { expired: "danger", expiring: "warning", pending: "info" };
const statusTagType = {
  draft: "info",
  approving: "warning",
  approved: "primary",
  signed: "success",
  archived: "info",
  terminated: "danger",
};
function feeRange(p) {
  const unit = p.price_unit ? `/${p.price_unit}` : "";
  const hasFixed = p.min_price != null && Number(p.fixed_count ?? 1) > 0;
  const hasMarket = Number(p.market_count || 0) > 0;
  const fmt = (n) => `¥${Number(n).toFixed(2)}`;
  let fixedText = "";
  if (hasFixed) {
    const min = Number(p.min_price || 0);
    const max = Number(p.max_price || 0);
    fixedText = min === max ? `${fmt(min)}${unit}` : `${fmt(min)}–${fmt(max)}${unit}`;
  }
  if (hasFixed && hasMarket) return `${fixedText} · 市场价`;
  if (hasMarket) return `市场行情价${unit}`;
  return fixedText || "—";
}
function money(n) {
  const v = Number(n || 0);
  return v >= 10000 ? `${(v / 10000).toFixed(1)}万` : v.toFixed(0);
}

// Payment amounts need cents: a 1,200.50 receivable should not read as 1,200.
function moneyExact(n) {
  return Number(n || 0).toLocaleString("zh-CN", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  });
}

async function load({ silent = false } = {}) {
  if (!silent) loading.value = true;
  try {
    const [main, chart] = await Promise.all([
      api.get("/dashboard"),
      api.get("/dashboard/stats"),
    ]);
    data.value = main.data;
    stats.value = chart.data;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    if (!silent) loading.value = false;
  }
}

// ---- 卡片 click-through：携带对应查询条件跳转合同台账 ----------------------
const expiryKeys = {
  "已过期": "overdue",
  "30 天内": "within30",
  "31-90 天": "31_90",
  "90 天以上": "90plus",
};

function openLedger(query = {}) {
  const clean = Object.fromEntries(
    Object.entries(query).filter(([, value]) => value !== "" && value != null)
  );
  router.push({ path: "/contracts", query: clean });
}
function openList(status) {
  openLedger({ status });
}
function openPricing(key) {
  openLedger({ pricing_type: key });
}
function openExpiry(label) {
  const key = expiryKeys[label];
  if (key) openLedger({ expiry: key });
}
function openCounterparty(name) {
  if (name) openLedger({ counterparty: name });
}
function openFeeProject(p) {
  openLedger({ fee_item: p.item_name, fee_unit: p.price_unit || "" });
}
function openTagView(query = {}) {
  const clean = Object.fromEntries(
    Object.entries(query).filter(([, value]) => value !== "" && value != null)
  );
  router.push({ path: "/tags/summary", query: clean });
}
function openGroupView(query = {}) {
  const clean = Object.fromEntries(
    Object.entries(query).filter(([, value]) => value !== "" && value != null)
  );
  router.push({ path: "/groups/summary", query: clean });
}
const groupRows = computed(() => stats.value?.by_group || []);

onMounted(() => load());
// 任意新增/修改/删除后自动重载；被页签缓存时在重新激活后刷新。
useDataRefresh(() => load({ silent: true }), { immediate: false });
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">工作台</div>
        <div class="page-heading-sub">优先处理待办、到期与盖章件；下方查看金额与分布分析</div>
      </div>
      <div class="page-actions">
        <el-button v-if="can('contract:read')" @click="router.push('/contracts')">
          <el-icon><FolderOpened /></el-icon> 合同台账
        </el-button>
        <el-button v-if="can('group:read')" @click="openGroupView()">
          <el-icon><DataAnalysis /></el-icon> 分组视图
        </el-button>
        <el-button v-if="can('contract:read') || can('tag:read')" @click="openTagView()">
          <el-icon><CollectionTag /></el-icon> 标签视图
        </el-button>
        <span
          v-if="can('contract:external') || (can('contract:signed_entry') && can('contract:read')) || can('contract:create')"
          class="action-divider"
          aria-hidden="true"
        ></span>
        <el-button v-if="can('contract:external')" @click="router.push('/contracts/external/new')">
          <el-icon><Upload /></el-icon> 外部登记
        </el-button>
        <el-button v-if="can('contract:signed_entry') && can('contract:read')" @click="router.push('/signed-contracts/new')">
          <el-icon><DocumentAdd /></el-icon> 录入已签
        </el-button>
        <el-button v-if="can('contract:create')" type="primary" @click="router.push('/contracts/new')">
          <el-icon><Plus /></el-icon> 新建合同
        </el-button>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card is-clickable" @click="openLedger()">
        <div class="kpi-label">合同总数</div>
        <div class="kpi-value">{{ stats?.total_count ?? data?.total ?? 0 }}</div>
        <div class="kpi-hint">当前可见范围内的全部合同</div>
      </div>
      <div class="kpi-card is-clickable" @click="openLedger({ pricing_type: 'fixed_total,unit_price,mixed' })">
        <div class="kpi-label">付款金额合计</div>
        <div class="kpi-value">¥{{ moneyExact(paymentAmount) }}</div>
        <div class="kpi-hint">仅统计付款类模式（付款 / 付款按量 / 付款+付款按量）</div>
      </div>
      <div class="kpi-card is-clickable" @click="openLedger({ pricing_type: 'receivable_fixed,receivable_unit,receivable_mixed' })">
        <div class="kpi-label">收款金额合计</div>
        <div class="kpi-value">¥{{ moneyExact(receivableAmount) }}</div>
        <div class="kpi-hint">仅统计收款类模式（收款 / 收款按量 / 收款+收款按量）</div>
      </div>
      <div class="kpi-card is-clickable" @click="openLedger({ pricing_type: 'unit_price,mixed,receivable_unit,receivable_mixed' })">
        <div class="kpi-label">按量计费合同</div>
        <div class="kpi-value">{{ variableContracts }}</div>
        <div class="kpi-hint">
          处理费 {{ feeStats.item_count ?? 0 }} 项 · 涉及 {{ feeStats.contract_count ?? 0 }} 份合同
        </div>
    
  </div>
      <div class="kpi-card is-clickable" @click="openTagView({ renewal: 'expired,expiring' })">
        <div class="kpi-label">需关注续签标签</div>
        <div class="kpi-value" :class="{ 'is-alert': renewalAlertCount > 0 }">{{ renewalAlertCount }}</div>
        <div class="kpi-hint">
          已到期 {{ renewalCounts.expired || 0 }} · 30 天内 {{ renewalCounts.expiring || 0 }}
          <template v-if="renewalCounts.pending"> · 办理中 {{ renewalCounts.pending }}</template>
        </div>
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

    <el-row :gutter="14" class="dash-row">
      <el-col :xs="24" :sm="12" :lg="6">
        <div class="panel dash-panel">
          <div class="panel-head">
            <span class="panel-title"><el-icon><AlarmClock /></el-icon>未来 30 天到期</span>
            <el-button link type="primary" @click="openLedger({ expiry: 'within30' })">查看全部</el-button>
          </div>
          <div v-if="data?.due_soon?.length" class="feed dash-scroll">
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
                <div v-if="(item.tag_labels || []).length" class="feed-tags">
                  <el-tag
                    v-for="label in item.tag_labels"
                    :key="label"
                    size="small"
                    effect="plain"
                  >{{ label }}</el-tag>
                </div>
              </div>
            </div>
          </div>
          <div v-else class="empty-state dash-scroll"><el-icon><Calendar /></el-icon>暂无未来 30 天到期的合同</div>
        </div>
      </el-col>

      <el-col :xs="24" :sm="12" :lg="6">
        <div class="panel dash-panel">
          <div class="panel-head">
            <span class="panel-title"><el-icon><Inbox /></el-icon>待办审批</span>
            <el-button link type="primary" @click="router.push('/approvals')">去处理</el-button>
          </div>
          <div v-if="data?.todos?.length" class="feed dash-scroll">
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
          <div v-else class="empty-state dash-scroll"><el-icon><CircleCheck /></el-icon>{{ todoEmpty }}</div>
        </div>
      </el-col>

      <el-col :xs="24" :sm="12" :lg="6">
        <div class="panel dash-panel">
          <div class="panel-head">
            <span class="panel-title"><el-icon><UploadFilled /></el-icon>待上传盖章件</span>
          </div>
          <div v-if="data?.pending_sealed?.length" class="feed dash-scroll">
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
          <div v-else class="empty-state dash-scroll"><el-icon><DocumentChecked /></el-icon>没有待上传盖章件的合同</div>
        </div>
      </el-col>

      <el-col :xs="24" :sm="12" :lg="6">
        <div class="panel dash-panel">
          <div class="panel-head">
            <span class="panel-title"><el-icon><Money /></el-icon>收付款概览</span>
          </div>
          <div v-if="stats?.payments?.length" class="pay-list dash-scroll">
            <div v-for="p in stats.payments" :key="p.key" class="pay-row">
              <div class="pay-head">
                <span class="pay-name">{{ p.label }}</span>
                <el-tag v-if="p.overdue > 0" size="small" type="danger" effect="light">
                  逾期 {{ moneyExact(p.overdue) }}
                </el-tag>
                <span v-else-if="p.count && p.settled_count === p.count" class="tool-hint">已全部结清</span>
              </div>
              <div class="pay-metrics">
                <div class="pay-metric">
                  <span class="pay-label">计划</span>
                  <span class="pay-value">{{ moneyExact(p.plan) }}</span>
                </div>
                <div class="pay-metric">
                  <span class="pay-label">已{{ p.key === "receivable" ? "收" : "付" }}</span>
                  <span class="pay-value">{{ moneyExact(p.paid) }}</span>
                </div>
                <div class="pay-metric">
                  <span class="pay-label">未{{ p.key === "receivable" ? "收" : "付" }}</span>
                  <span class="pay-value is-strong">{{ moneyExact(p.outstanding) }}</span>
                </div>
              </div>
            </div>
          </div>
          <div v-else class="empty-state dash-scroll"><el-icon><Money /></el-icon>还没有登记收付款计划</div>
        </div>
      </el-col>
    </el-row>


    <el-row :gutter="14" class="dash-row">
      <el-col :xs="24" :lg="16">
        <div class="panel dash-panel dash-panel-wide">
          <div class="panel-head">
            <span class="panel-title"><el-icon><WarningFilled /></el-icon>标签续签提醒</span>
            <span class="tool-hint">已到期、30 天内到期或续签办理中的标签合同</span>
            <el-button link type="primary" @click="openTagView({ renewal: 'expired,expiring,pending' })">标签视图</el-button>
          </div>
          <div v-if="renewalAlerts.length" class="tag-expiry-list dash-scroll">
            <div
              v-for="item in renewalAlerts"
              :key="item.value"
              class="tag-expiry-row"
              @click="router.push({ path: '/contracts', query: { tag: item.value } })"
            >
              <div class="tag-expiry-tags">
                <el-tag effect="plain">{{ item.label }}</el-tag>
                <el-tag :type="renewalTone[item.renewal_status] || 'info'" size="small" effect="light">
                  {{ item.renewal_label }}
                </el-tag>
              </div>
              <div class="tag-expiry-main">
                <div class="tag-expiry-title">{{ item.latest_contract_title || "—" }}</div>
                <div class="tag-expiry-meta">
                  {{ item.latest_contract_no }} · {{ item.latest_counterparty }} · 到期 {{ item.latest_end_date }}
                </div>
              </div>
              <span class="tag-expiry-hint">{{ item.renewal_hint }}</span>
              <span class="tag-expiry-link">查看合同</span>
            </div>
          </div>
          <div v-else class="empty-state dash-scroll">
            <el-icon><CircleCheck /></el-icon>没有需要续签的标签合同
          </div>
        </div>
      </el-col>

      <el-col :xs="24" :lg="8">
        <div class="panel dash-panel dash-panel-wide">
          <div class="panel-head">
            <span class="panel-title"><el-icon><Clock /></el-icon>最近更新合同</span>
            <el-button v-if="can('contract:read')" link type="primary" @click="router.push('/contracts')">
              查看全部
            </el-button>
          </div>
          <div v-if="recentContracts.length" class="feed dash-scroll">
            <div
              v-for="item in recentContracts"
              :key="item.id"
              class="feed-item"
              @click="router.push(`/contracts/${item.id}`)"
            >
              <div class="feed-icon"><el-icon><Document /></el-icon></div>
              <div class="feed-main">
                <div class="feed-title">{{ item.title }}</div>
                <div class="feed-meta">{{ item.contract_no }} · {{ item.counterparty }}</div>
                <div class="recent-meta">
                  <el-tag size="small" :type="statusTagType[item.status] || 'info'" effect="light">
                    {{ statusName[item.status] || item.status }}
                  </el-tag>
                  <span v-if="item.pricing_label" class="tool-hint">{{ item.pricing_label }}</span>
                  <span v-if="item.amount != null" class="tool-hint">¥{{ moneyExact(item.amount) }}</span>
                </div>
              </div>
            </div>
          </div>
          <div v-else class="empty-state dash-scroll"><el-icon><Document /></el-icon>暂无合同</div>
        </div>
      </el-col>
    </el-row>
    <div class="dash-analysis">
      <section class="dash-section">
        <div class="dash-section-head">
          <span class="dash-section-title"><el-icon><TrendCharts /></el-icon>金额趋势<span class="dash-section-sub">近 12 月新增金额走势</span></span>
        </div>
        <div class="chart-grid is-single">
          <div class="panel chart-card dash-panel">
            <div class="panel-head">
              <span class="panel-title"><el-icon><TrendCharts /></el-icon>近 12 月新增金额</span>
              <span class="tool-hint">累计 {{ money(stats?.total_amount) }}</span>
            </div>
            <div class="bar-chart dash-scroll">
              <div v-for="m in stats?.by_month || []" :key="m.key" class="bar-col" :title="`${m.key} · ${money(m.amount)} · ${m.count} 份`">
                <div class="bar-track">
                  <div class="bar-fill" :style="{ height: `${(m.amount / maxAmount) * 100}%` }"></div>
                </div>
                <div class="bar-label">{{ m.key.slice(2) }}</div>
              </div>
              <div v-if="!stats?.by_month?.length" class="empty-state">暂无数据</div>
            </div>
          </div>
        </div>
      </section>
      <section class="dash-section">
        <div class="dash-section-head">
          <span class="dash-section-title"><el-icon><PieChart /></el-icon>状态与计价<span class="dash-section-sub">合同状态与计价方式构成</span></span>
        </div>
        <div class="chart-grid is-two">
          <div class="panel chart-card dash-panel">
            <div class="panel-head"><span class="panel-title"><el-icon><PieChart /></el-icon>状态分布</span></div>
            <div class="donut-wrap dash-scroll">
              <div class="donut" :style="{ background: donutGradient }">
                <div class="donut-hole">
                  <div class="donut-total">{{ stats?.total_count ?? 0 }}</div>
                  <div class="stat-label">份合同</div>
                </div>
              </div>
              <div class="donut-legend">
                <div
                  v-for="s in statusSlices"
                  :key="s.label"
                  class="legend-row is-clickable"
                  @click="openList(s.key)"
                >
                  <span class="legend-dot" :style="{ background: s.color }"></span>
                  <span class="legend-label">{{ s.label }}</span>
                  <span class="legend-value">{{ s.count }}</span>
                </div>
                <div v-if="!statusSlices.length" class="tool-hint">暂无数据</div>
              </div>
            </div>
          </div>
          <div class="panel chart-card dash-panel">
            <div class="panel-head">
              <span class="panel-title"><el-icon><Coin /></el-icon>计价方式分布</span>
              <span class="tool-hint">按量模式单价不计入付款统计</span>
            </div>
            <div class="donut-wrap dash-scroll">
              <div class="donut" :style="{ background: pricingGradient }">
                <div class="donut-hole">
                  <div class="donut-total">{{ stats?.total_count ?? 0 }}</div>
                  <div class="stat-label">份合同</div>
                </div>
              </div>
              <div class="donut-legend">
                <div
                  v-for="p in pricingSlices"
                  :key="p.key"
                  class="legend-row is-clickable"
                  @click="openPricing(p.key)"
                >
                  <span class="legend-dot" :style="{ background: p.color }"></span>
                  <span class="legend-label">{{ p.label }}</span>
                  <span class="legend-value">{{ p.count }}</span>
                </div>
                <div v-if="!pricingSlices.length" class="tool-hint">暂无数据</div>
              </div>
            </div>
          </div>
        </div>
      </section>
      <section class="dash-section">
        <div class="dash-section-head">
          <span class="dash-section-title"><el-icon><DataAnalysis /></el-icon>分布明细<span class="dash-section-sub">到期、相对方、处理费与分组</span></span>
        </div>
        <div class="chart-grid is-two">
          <div class="panel chart-card dash-panel">
            <div class="panel-head"><span class="panel-title"><el-icon><Timer /></el-icon>合同到期分布</span></div>
            <div class="hbar-list dash-scroll">
              <div
                v-for="e in stats?.expiry || []"
                :key="e.key"
                class="hbar-row is-clickable"
                @click="openExpiry(e.key)"
              >
                <span class="hbar-label">{{ e.key }}</span>
                <div class="hbar-track">
                  <div class="hbar-fill" :style="{ width: `${(e.count / maxBarValue(stats?.expiry, 'count')) * 100}%` }"></div>
                </div>
                <span class="hbar-value">{{ e.count }}</span>
              </div>
            </div>
          </div>
          <div class="panel chart-card dash-panel">
            <div class="panel-head"><span class="panel-title"><el-icon><OfficeBuilding /></el-icon>相对方金额 TOP6</span></div>
            <div class="hbar-list dash-scroll">
              <div
                v-for="(r, i) in stats?.top_counterparties || []"
                :key="r.key"
                class="hbar-row is-clickable"
                @click="openCounterparty(r.key)"
              >
                <span class="hbar-label" :title="r.key">{{ r.key }}</span>
                <div class="hbar-track">
                  <div class="hbar-fill" :style="{ width: `${(r.amount / maxBarValue(stats?.top_counterparties)) * 100}%`, background: chartColors[i % chartColors.length] }"></div>
                </div>
                <span class="hbar-value">{{ money(r.amount) }}</span>
              </div>
              <div v-if="!stats?.top_counterparties?.length" class="empty-state">暂无数据</div>
            </div>
          </div>
          <div class="panel chart-card dash-panel">
            <div class="panel-head">
              <span class="panel-title"><el-icon><PriceTag /></el-icon>处理费项目</span>
              <span class="tool-hint">仅作计价规则，不参与金额统计</span>
            </div>
            <div v-if="feeProjects.length" class="fee-project-list dash-scroll">
              <div
                v-for="p in feeProjects"
                :key="`${p.item_name}|${p.price_unit}`"
                class="fee-project-row is-clickable"
                @click="openFeeProject(p)"
              >
                <div class="fee-project-main">
                  <div class="fee-project-name">{{ p.item_name }}</div>
                  <div class="fee-project-meta">
                    {{ p.contract_count }} 份合同 · {{ p.item_count }} 项
                  </div>
                </div>
                <div class="fee-project-price">{{ feeRange(p) }}</div>
              </div>
            </div>
            <div v-else class="empty-state dash-scroll">
              <el-icon><PriceTag /></el-icon>暂无处理费明细（按量计费合同登记后显示）
            </div>
          </div>
          <div class="panel chart-card dash-panel">
            <div class="panel-head">
              <span class="panel-title"><el-icon><Collection /></el-icon>分组分布</span>
              <el-button link type="primary" @click="openGroupView()">分组视图</el-button>
            </div>
            <div class="hbar-list dash-scroll">
              <div
                v-for="(g, i) in groupRows"
                :key="g.key"
                class="hbar-row is-clickable"
                :title="`${g.key} · ${g.count} 份 · ¥${moneyExact(g.amount)}`"
                @click="openGroupView({ keyword: g.key })"
              >
                <span class="hbar-label" :title="g.key">{{ g.key }}</span>
                <div class="hbar-track">
                  <div class="hbar-fill" :style="{ width: `${(g.amount / maxBarValue(groupRows)) * 100}%`, background: chartColors[i % chartColors.length] }"></div>
                </div>
                <span class="hbar-value">{{ g.count }}</span>
              </div>
              <div v-if="!groupRows.length" class="empty-state">暂无数据</div>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.action-divider { width: 1px; height: 18px; background: var(--app-line); margin: 0 2px; }
.dash-row { margin-bottom: 14px; }
.dash-analysis { margin-top: 18px; }
.dash-section { margin-bottom: 18px; }
.dash-section:last-child { margin-bottom: 4px; }
.dash-section-head { display: flex; align-items: center; margin: 0 0 10px; }
.dash-section-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 750;
  color: var(--app-ink);
  line-height: 1.4;
  padding-left: 10px;
  border-left: 3px solid var(--app-primary);
}
.dash-section-title .el-icon { color: var(--app-primary); font-size: 15px; }
.dash-section-sub { font-size: 12px; font-weight: 500; color: var(--app-muted); margin-left: 6px; }

/* 列表面板固定高度，内容超出时只滚动面板内部，避免工作台无限变长 */
.dash-panel {
  display: flex;
  flex-direction: column;
  height: var(--dash-panel-h, 380px);
}
.dash-panel-wide { --dash-panel-h: 360px; }
.chart-card.dash-panel { --dash-panel-h: 272px; }
.chart-grid.is-single > .chart-card.dash-panel { --dash-panel-h: 232px; }
.dash-panel > .panel-head { flex: none; }
.dash-panel > .dash-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: var(--app-line) transparent;
}
.dash-panel > .dash-scroll::-webkit-scrollbar { width: 6px; height: 6px; }
.dash-panel > .dash-scroll::-webkit-scrollbar-track { background: transparent; }
.dash-panel > .dash-scroll::-webkit-scrollbar-thumb {
  background: var(--app-line);
  border-radius: 6px;
}
.dash-panel > .dash-scroll::-webkit-scrollbar-thumb:hover { background: #cbd5e1; }
.dash-panel > .empty-state.dash-scroll { padding: 26px 16px; }
.bar-chart.dash-scroll { flex: 1 0 158px; }
.feed-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 5px; }
.stat-grid {
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}
.kpi-card {
  display: flex;
  flex-direction: column;
  justify-content: center;
  min-height: 106px;
  background: var(--app-surface);
  border: 1px solid var(--app-line);
  border-radius: 12px;
  padding: 14px 16px;
  min-width: 0;
}
.kpi-card.is-clickable { cursor: pointer; transition: border-color 0.15s ease, box-shadow 0.15s ease; }
.kpi-card.is-clickable:hover {
  border-color: rgba(79, 70, 229, 0.35);
  box-shadow: 0 6px 18px rgba(79, 70, 229, 0.08);
}
.kpi-label { font-size: 12px; color: var(--app-muted); font-weight: 600; }
.kpi-value {
  font-size: 24px;
  font-weight: 750;
  color: var(--app-ink);
  line-height: 1.3;
  margin-top: 4px;
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kpi-value.is-alert { color: #e11d48; }
.kpi-hint { font-size: 11.5px; color: var(--app-muted); margin-top: 4px; }
.fee-project-list { padding: 6px 16px 12px; }
.fee-project-row {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 9px 4px; border-bottom: 1px solid var(--app-line-soft);
  border-radius: 6px;
}
.fee-project-row.is-clickable { cursor: pointer; }
.fee-project-row.is-clickable:hover { background: #f8faff; }
.fee-project-row:last-child { border-bottom: 0; }
.fee-project-main { min-width: 0; }
.fee-project-name {
  font-size: 13px; font-weight: 650; color: var(--app-ink);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.fee-project-meta { font-size: 11.5px; color: var(--app-muted); margin-top: 2px; }
.fee-project-price {
  font-size: 12.5px; font-weight: 700; color: var(--app-primary);
  white-space: nowrap; font-variant-numeric: tabular-nums;
}
.tag-expiry-list { padding: 4px 16px 12px; }
.tag-expiry-row {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 4px; border-bottom: 1px solid var(--app-line-soft);
  cursor: pointer; border-radius: 6px;
}
.tag-expiry-row:last-child { border-bottom: 0; }
.tag-expiry-row:hover { background: #f8faff; }
.tag-expiry-tags { display: flex; align-items: center; gap: 6px; flex: none; }
.tag-expiry-main { min-width: 0; flex: 1; }
.tag-expiry-title {
  font-size: 13px; font-weight: 650; color: var(--app-ink);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.tag-expiry-meta { font-size: 11.5px; color: var(--app-muted); margin-top: 2px; }
.tag-expiry-hint {
  color: var(--app-muted); font-size: 12px; flex: none; max-width: 240px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.tag-expiry-link { color: var(--app-primary); font-size: 12.5px; font-weight: 600; flex: none; }
.recent-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-top: 5px; }
.chart-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.chart-grid.is-single { grid-template-columns: 1fr; }
@media (max-width: 1200px) {
  .stat-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 1100px) and (min-width: 641px) {
  .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .kpi-card:last-child { grid-column: 1 / -1; }
}
@media (max-width: 640px) {
  .chart-grid, .chart-grid.is-single { grid-template-columns: 1fr; }
  .kpi-grid { grid-template-columns: 1fr; }
  .stat-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .tag-expiry-row { flex-wrap: wrap; }
  .tag-expiry-hint { max-width: 100%; flex-basis: 100%; }
  .dash-panel { --dash-panel-h: 320px; }
  .chart-card.dash-panel { --dash-panel-h: 260px; }
  .chart-grid.is-single > .chart-card.dash-panel { --dash-panel-h: 220px; }
  .dash-section-sub { display: none; }
}
.donut-wrap { display: flex; align-items: center; gap: 18px; padding: 14px 18px 18px; }
.donut {
  width: 116px; height: 116px; border-radius: 50%; flex: none;
  display: grid; place-items: center;
}
.donut-hole {
  width: 76px; height: 76px; border-radius: 50%; background: var(--app-surface);
  display: grid; place-items: center; align-content: center; text-align: center;
}
.donut-total { font-size: 22px; font-weight: 700; color: var(--app-ink); line-height: 1; }
.donut-legend { flex: 1; min-width: 0; }
.legend-row { display: flex; align-items: center; gap: 8px; font-size: 12px; padding: 2px 0; }
.legend-row.is-clickable { cursor: pointer; border-radius: 4px; padding: 2px 4px; margin: 0 -4px; }
.legend-row.is-clickable:hover { background: #f4f6fb; }
.legend-dot { width: 9px; height: 9px; border-radius: 3px; flex: none; }
.legend-label { color: var(--app-ink-soft); flex: 1; }
.legend-value { font-weight: 700; color: var(--app-ink); }
.bar-chart { display: flex; align-items: flex-end; justify-content: center; gap: 10px; min-height: 158px; padding: 16px 20px 8px; }
.bar-col { flex: 1 1 0; max-width: 56px; display: flex; flex-direction: column; align-items: center; height: 100%; min-width: 0; }
.bar-track { flex: 1; width: 100%; display: flex; align-items: flex-end; }
.bar-fill {
  width: 100%; min-height: 2px; border-radius: 4px 4px 0 0;
  background: var(--app-primary); transition: height 0.3s ease;
}
.bar-label { font-size: 10px; color: var(--app-muted); margin-top: 6px; white-space: nowrap; }
.hbar-list { padding: 12px 18px 18px; }
.hbar-row { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; font-size: 12px; }
.hbar-row.is-clickable { cursor: pointer; border-radius: 6px; padding: 3px 4px; margin: -3px -4px 7px; }
.hbar-row.is-clickable:hover { background: #f8faff; }
.hbar-label { width: 74px; flex: none; color: var(--app-ink-soft); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hbar-track { flex: 1; height: 10px; background: var(--app-line-soft); border-radius: 6px; overflow: hidden; }
.hbar-fill { height: 100%; border-radius: 6px; background: var(--app-primary); transition: width 0.3s ease; }
.hbar-value { width: 48px; flex: none; text-align: right; font-weight: 700; color: var(--app-ink); }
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

.pay-list { padding: 6px 16px 12px; }
.pay-row { padding: 10px 0; border-bottom: 1px solid var(--app-line-soft); }
.pay-row:last-child { border-bottom: 0; }
.pay-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.pay-name { font-size: 13px; font-weight: 750; color: var(--app-ink); }
.pay-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.pay-metric { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.pay-label { font-size: 11px; color: var(--app-muted); }
.pay-value {
  font-size: 13px;
  font-weight: 650;
  color: var(--app-ink-soft);
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pay-value.is-strong { color: var(--app-ink); font-weight: 750; }
</style>
