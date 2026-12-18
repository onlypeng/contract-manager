<script setup>
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, session } from "../api";
import { useDataRefresh } from "../asyncTable";
import { todoEmpty } from "../noticeText";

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
const perms = computed(() => session.meta?.permissions || {});

const statusSlices = computed(() => {
  const rows = stats.value?.by_status || [];
  const total = rows.reduce((sum, r) => sum + r.count, 0) || 0;
  let acc = 0;
  return rows.filter((r) => r.count > 0).map((r) => {
    const start = acc;
    const pct = total ? (r.count / total) * 100 : 0;
    acc += pct;
    return {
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

function openList(status) {
  router.push({ path: "/contracts", query: { status } });
}

onMounted(() => load());
// 任意新增/修改/删除后自动重载；被页签缓存时在重新激活后刷新。
useDataRefresh(() => load({ silent: true }), { immediate: false });
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div class="page-actions">
        <el-button v-if="perms.menus?.group_summary" @click="router.push('/groups/summary')">
          <el-icon><DataAnalysis /></el-icon> 分组视图
        </el-button>
        <el-button v-if="perms.menus?.contracts || perms.menus?.contract_tags" @click="router.push('/tags/summary')">
          <el-icon><CollectionTag /></el-icon> 标签视图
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

    <div class="chart-grid">
      <div class="panel chart-card">
        <div class="panel-head"><span class="panel-title"><el-icon><PieChart /></el-icon>状态分布</span></div>
        <div class="donut-wrap">
          <div class="donut" :style="{ background: donutGradient }">
            <div class="donut-hole">
              <div class="donut-total">{{ stats?.total_count ?? 0 }}</div>
              <div class="stat-label">份合同</div>
            </div>
          </div>
          <div class="donut-legend">
            <div v-for="s in statusSlices" :key="s.label" class="legend-row">
              <span class="legend-dot" :style="{ background: s.color }"></span>
              <span class="legend-label">{{ s.label }}</span>
              <span class="legend-value">{{ s.count }}</span>
            </div>
            <div v-if="!statusSlices.length" class="tool-hint">暂无数据</div>
          </div>
        </div>
      </div>

      <div class="panel chart-card">
        <div class="panel-head">
          <span class="panel-title"><el-icon><TrendCharts /></el-icon>近 12 月新增金额</span>
          <span class="tool-hint">累计 {{ money(stats?.total_amount) }}</span>
        </div>
        <div class="bar-chart">
          <div v-for="m in stats?.by_month || []" :key="m.key" class="bar-col" :title="`${m.key} · ${money(m.amount)} · ${m.count} 份`">
            <div class="bar-track">
              <div class="bar-fill" :style="{ height: `${(m.amount / maxAmount) * 100}%` }"></div>
            </div>
            <div class="bar-label">{{ m.key.slice(2) }}</div>
          </div>
          <div v-if="!stats?.by_month?.length" class="empty-state">暂无数据</div>
        </div>
      </div>

      <div class="panel chart-card">
        <div class="panel-head"><span class="panel-title"><el-icon><Timer /></el-icon>合同到期分布</span></div>
        <div class="hbar-list">
          <div v-for="e in stats?.expiry || []" :key="e.key" class="hbar-row">
            <span class="hbar-label">{{ e.key }}</span>
            <div class="hbar-track">
              <div class="hbar-fill" :style="{ width: `${(e.count / maxBarValue(stats?.expiry, 'count')) * 100}%` }"></div>
            </div>
            <span class="hbar-value">{{ e.count }}</span>
          </div>
        </div>
      </div>

      <div class="panel chart-card">
        <div class="panel-head"><span class="panel-title"><el-icon><OfficeBuilding /></el-icon>相对方金额 TOP6</span></div>
        <div class="hbar-list">
          <div v-for="(r, i) in stats?.top_counterparties || []" :key="r.key" class="hbar-row">
            <span class="hbar-label" :title="r.key">{{ r.key }}</span>
            <div class="hbar-track">
              <div class="hbar-fill" :style="{ width: `${(r.amount / maxBarValue(stats?.top_counterparties)) * 100}%`, background: chartColors[i % chartColors.length] }"></div>
            </div>
            <span class="hbar-value">{{ money(r.amount) }}</span>
          </div>
          <div v-if="!stats?.top_counterparties?.length" class="empty-state">暂无数据</div>
        </div>
      </div>
    </div>

    <el-row :gutter="14">
      <el-col :xs="24" :sm="12" :lg="6">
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
          <div v-else class="empty-state"><el-icon><Calendar /></el-icon>暂无未来 30 天到期的合同</div>
        </div>
      </el-col>

      <el-col :xs="24" :sm="12" :lg="6">
        <div class="panel h100">
          <div class="panel-head">
            <span class="panel-title"><el-icon><Inbox /></el-icon>待办审批</span>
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
          <div v-else class="empty-state"><el-icon><CircleCheck /></el-icon>{{ todoEmpty }}</div>
        </div>
      </el-col>

      <el-col :xs="24" :sm="12" :lg="6">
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

      <el-col :xs="24" :sm="12" :lg="6">
        <div class="panel h100">
          <div class="panel-head">
            <span class="panel-title"><el-icon><Money /></el-icon>收付款概览</span>
          </div>
          <div v-if="stats?.payments?.length" class="pay-list">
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
          <div v-else class="empty-state"><el-icon><Money /></el-icon>还没有登记收付款计划</div>
        </div>
      </el-col>
    </el-row>

    <div class="panel" style="margin-top: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><WarningFilled /></el-icon>标签合同到期提醒</span>
        <span class="tool-hint">未来 30 天内到期、带有标签的合同，按标签汇总</span>
      </div>
      <div v-if="data?.tag_expiring?.length" class="tag-expiry-list">
        <div
          v-for="item in data.tag_expiring"
          :key="item.value"
          class="tag-expiry-row"
          @click="router.push({ path: '/contracts', query: { tag: item.value } })"
        >
          <el-tag effect="plain">{{ item.label }}</el-tag>
          <span class="tag-expiry-count">{{ item.count }} 份合同</span>
          <span class="tag-expiry-date">最近到期：{{ item.nearest_end_date }}</span>
          <span class="tag-expiry-link">查看合同</span>
        </div>
      </div>
      <div v-else class="empty-state"><el-icon><CircleCheck /></el-icon>未来 30 天没有带标签的合同到期</div>
    </div>
  </div>
</template>

<style scoped>
.h100 { height: 100%; }
.feed-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 5px; }
.tag-expiry-list { padding: 4px 16px 12px; }
.tag-expiry-row {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 4px; border-bottom: 1px solid var(--app-line-soft);
  cursor: pointer; border-radius: 6px;
}
.tag-expiry-row:last-child { border-bottom: 0; }
.tag-expiry-row:hover { background: #f8faff; }
.tag-expiry-count { font-weight: 700; color: var(--app-ink); font-size: 13px; }
.tag-expiry-date { color: var(--app-muted); font-size: 12.5px; flex: 1; }
.tag-expiry-link { color: var(--app-primary); font-size: 12.5px; font-weight: 600; }
.chart-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 14px;
}
@media (max-width: 1200px) { .chart-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 640px) { .chart-grid { grid-template-columns: 1fr; } }
.chart-card { min-height: 220px; }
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
.legend-dot { width: 9px; height: 9px; border-radius: 3px; flex: none; }
.legend-label { color: var(--app-ink-soft); flex: 1; }
.legend-value { font-weight: 700; color: var(--app-ink); }
.bar-chart { display: flex; align-items: flex-end; gap: 6px; height: 150px; padding: 14px 18px 6px; }
.bar-col { flex: 1; display: flex; flex-direction: column; align-items: center; height: 100%; min-width: 0; }
.bar-track { flex: 1; width: 100%; display: flex; align-items: flex-end; }
.bar-fill {
  width: 100%; min-height: 2px; border-radius: 4px 4px 0 0;
  background: var(--app-primary); transition: height 0.3s ease;
}
.bar-label { font-size: 10px; color: var(--app-muted); margin-top: 6px; white-space: nowrap; }
.hbar-list { padding: 12px 18px 18px; }
.hbar-row { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; font-size: 12px; }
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
