<script setup>
import { ref } from "vue";
import { useRouter } from "vue-router";
import { api } from "../api";
import { useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const router = useRouter();
const items = ref([]);
const totals = ref({
  tag_count: 0,
  total_count: 0,
  tagged_count: 0,
  untagged_count: 0,
  due_count: 0,
  amount_sum: 0,
});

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
</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-actions">
        <el-button @click="router.push('/')"><el-icon><Back /></el-icon>返回</el-button>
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
        <span class="tool-hint">点击行查看该标签下的合同；同一合同可带多个标签，分别计入各标签</span>
      </div>
      <DataTable :loading="loading" :data="items" empty-text="暂无标签" @row-click="openTag">
        <el-table-column prop="tag_label" label="标签" min-width="200">
          <template #default="{ row }">
            <strong>{{ row.tag_label }}</strong>
            <el-tag v-if="row.is_active === false" size="small" type="info" style="margin-left: 8px">已停用</el-tag>
            <el-tag v-if="row.group_name" size="small" type="info" effect="plain" style="margin-left: 8px">{{ row.group_name }}</el-tag>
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
