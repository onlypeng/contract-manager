<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElNotification } from "element-plus";
import { api } from "../api";
import { usePermissions } from "../permissions";
import { useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const router = useRouter();
const rows = ref([]);
const { isBusy, run: runRow } = useRowBusy();
const tableRef = ref(null);
const totalLinks = ref(0);
const groupNames = ref([]);
const groupFilter = ref("");
const groupOptions = ref([]); // { name, is_active } from the group master

const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);
const form = reactive({
  id: null,
  name: "",
  group_name: "",
  description: "",
  is_active: true,
  renewal_enabled: true,
  sort_order: 0,
  sync_contracts: false,
});
const linked = ref(0);
const linkedContracts = ref([]);
const linkedCounterparties = ref(0);
const linkedTemplates = ref(0);
const counterpartySamples = ref([]);
const templateSamples = ref([]);

const deleteOpen = ref(false);
const deleting = ref(null);
const removeLinks = ref(false);

const { can } = usePermissions();
const canManage = computed(() => can("tag:manage"));
const activeCount = computed(() => rows.value.filter((t) => t.is_active).length);
const visibleRows = computed(() =>
  groupFilter.value
    ? rows.value.filter((row) => (row.group_name || "") === groupFilter.value)
    : rows.value
);

watch(groupFilter, () => tableRef.value?.resetPage());

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const [tagResponse, groupResponse] = await Promise.all([
    api.get("/tags"),
    api.get("/groups"),
  ]);
  if (isStale()) return;
  rows.value = tagResponse.data.items;
  totalLinks.value = tagResponse.data.total_links || 0;
  // Tag groups come from the group master (分组管理), never free text.
  groupOptions.value = (groupResponse.data.items || []).map((group) => ({
    name: group.name,
    is_active: Boolean(group.is_active),
  }));
  groupNames.value = groupOptions.value.map((group) => group.name);
});

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    id: null,
    name: "",
    group_name: groupFilter.value === "__none__" ? "" : (groupFilter.value || ""),
    description: "",
    is_active: true,
    renewal_enabled: true,
    sort_order: rows.value.length,
    sync_contracts: false,
  });
  linked.value = 0;
  linkedContracts.value = [];
  linkedCounterparties.value = 0;
  linkedTemplates.value = 0;
  counterpartySamples.value = [];
  templateSamples.value = [];
  dialogOpen.value = true;
}

async function openEdit(row) {
  await runRow(row, "edit", async () => {
    try {
      const response = await api.get(`/tags/${row.id}`);
      const tag = response.data.tag;
      dialogMode.value = "edit";
      Object.assign(form, {
        id: tag.id,
        name: tag.name,
        group_name: tag.group_name || "",
        description: tag.description || "",
        is_active: Boolean(tag.is_active),
        renewal_enabled: tag.renewal_enabled !== 0 && tag.renewal_enabled !== false,
        sort_order: tag.sort_order || 0,
        sync_contracts: false,
      });
      linked.value = response.data.linked || 0;
      linkedContracts.value = response.data.linked_contracts || [];
      linkedCounterparties.value = response.data.linked_counterparties || 0;
      linkedTemplates.value = response.data.linked_templates || 0;
      counterpartySamples.value = response.data.counterparty_samples || [];
      templateSamples.value = response.data.template_samples || [];
      // Renaming an in-use tag requires syncing; default the checkbox to on so
      // the user does not have to remember, while still showing the references.
      form.sync_contracts = linked.value > 0;
      dialogOpen.value = true;
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function save() {
  const fieldError = firstFieldError(form, { name: "标签名称" }, { name: 50 });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!form.name.trim()) {
    ElMessage.warning("请填写标签名称");
    return;
  }
  busy.value = true;
  try {
    const payload = {
      name: form.name.trim(),
      group_name: (form.group_name || "").trim(),
      description: form.description,
      is_active: form.is_active,
      renewal_enabled: form.renewal_enabled,
      sort_order: Number(form.sort_order) || 0,
      sync_contracts: form.sync_contracts,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/tags", payload)
      : await api.put(`/tags/${form.id}`, payload);
    const data = response.data || {};
    if (data.renamed && (data.synced || data.synced_counterparties || data.synced_templates)) {
      ElNotification.success({ title: "标签已更新并同步引用项", message: response.message, duration: 4500 });
    } else {
      ElMessage.success(response.message);
    }
    dialogOpen.value = false;
    refresh();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function toggle(row) {
  await runRow(row, "toggle", async () => {
    try {
      const response = await api.post(`/tags/${row.id}/toggle`, {});
      row.is_active = response.data?.is_active ?? !row.is_active;
      ElMessage.success(response.message);
      refresh();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

function openDelete(row) {
  deleting.value = row;
  removeLinks.value = false;
  deleteOpen.value = true;
}

async function confirmDelete() {
  if (!deleting.value) return;
  const hasRefs = deleting.value.contract_count
    || deleting.value.counterparty_count || deleting.value.template_count;
  if (hasRefs && !removeLinks.value) {
    ElMessage.warning("请勾选「同时移除所有引用」后再删除");
    return;
  }
  busy.value = true;
  try {
    const response = await api.del(`/tags/${deleting.value.id}`, {
      force: Boolean(hasRefs && removeLinks.value),
    });
    ElMessage.success(response.message);
    deleteOpen.value = false;
    const removedId = deleting.value.id;
    rows.value = rows.value.filter((item) => item.id !== removedId);
    refresh();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">标签管理</div>
        <div class="page-heading-sub">维护合同标签与续签规则，修改后同步引用项</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>新建标签
        </el-button>
      </div>
    </div>

    <div class="stat-grid stat-grid-3">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div><div class="stat-value">{{ rows.length }}</div><div class="stat-label">标签总数</div></div>
          <div class="stat-icon"><el-icon><PriceTag /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-green">
        <div class="stat-top">
          <div><div class="stat-value">{{ activeCount }}</div><div class="stat-label">已启用</div></div>
          <div class="stat-icon"><el-icon><CircleCheck /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-amber">
        <div class="stat-top">
          <div><div class="stat-value">{{ totalLinks }}</div><div class="stat-label">已打标签关联数</div></div>
          <div class="stat-icon"><el-icon><CollectionTag /></el-icon></div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><PriceTag /></el-icon>标签列表</span>
        <span class="tool-hint">标签分组取自「分组管理」中的分组；续签提醒按标签区分长期/年度合同与单次/一次性合同</span>
        <el-select
          v-model="groupFilter"
          clearable
          placeholder="全部分组"
          size="small"
          style="width: 170px; margin-left: auto"
        >
          <el-option label="未分组" value="__none__" />
          <el-option v-for="name in groupNames" :key="name" :label="name" :value="name" />
        </el-select>
      </div>
      <DataTable ref="tableRef" :data="visibleRows" :loading="loading" empty-text="暂无标签">
        <el-table-column label="分组" width="130">
          <template #default="{ row }">
            <el-tag v-if="row.group_name" size="small" type="info" effect="plain">{{ row.group_name }}</el-tag>
            <span v-else class="tool-hint">未分组</span>
          </template>
        </el-table-column>
        <el-table-column label="标签" min-width="180">
          <template #default="{ row }">
            <el-tag :type="row.is_active ? 'primary' : 'info'" effect="plain">{{ row.name }}</el-tag>
            <div v-if="row.description" class="tool-hint" style="margin-top: 4px">{{ row.description }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="续签提醒" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="row.renewal_enabled ? 'warning' : 'info'" effect="plain">
              {{ row.renewal_enabled ? "需续签" : "无需续签" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="使用合同数" width="110" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.contract_count || 0 }}</span></template>
        </el-table-column>
        <el-table-column prop="sort_order" label="排序" width="80" align="right" />
        <el-table-column label="操作" width="220" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push({ path: '/contracts', query: { tag: row.name } })">查看</el-button>
            <template v-if="canManage">
              <el-button link type="primary" :loading="isBusy(row, 'edit')" @click="openEdit(row)">编辑</el-button>
              <el-button link :loading="isBusy(row, 'toggle')" :disabled="isBusy(row, 'edit') || isBusy(row, 'toggle')" @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
              <el-button link type="danger" :disabled="isBusy(row)" @click="openDelete(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog v-model="dialogOpen" :title="dialogMode === 'create' ? '新建标签' : '编辑标签'" width="520px">
      <el-form label-position="top">
        <el-form-item label="标签名称" required>
          <el-input v-model="form.name" maxlength="50" show-word-limit placeholder="例如：年度框架 / 客户专用" />
        </el-form-item>
        <el-form-item label="分组">
          <el-select
            v-model="form.group_name"
            filterable
            clearable
            placeholder="可选，从「分组管理」中已有的分组选择"
            style="width: 100%"
          >
            <el-option
              v-for="group in groupOptions"
              :key="group.name"
              :label="group.is_active ? group.name : `${group.name}（已停用）`"
              :value="group.name"
              :disabled="!group.is_active && form.group_name !== group.name"
            />
          </el-select>
          <div class="tool-hint" style="margin-top: 4px">分组统一管理，如需新增请先到「分组管理」创建。</div>
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="2" placeholder="可选，方便识别用途" />
        </el-form-item>
        <el-form-item label="续签提醒">
          <el-switch
            v-model="form.renewal_enabled"
            active-text="需要续签提醒（长期/年度合同）"
            inactive-text="无需续签（单次/一次性合同）"
          />
          <div class="tool-hint" style="margin-top: 4px">
            在线监测运维、固危废委托处理等每年续签的长期标签保持开启；单次设备维修、单次技术支持等一次性合同请关闭，标签视图将显示「无需续签」且不计入需续签统计。
          </div>
        </el-form-item>
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="排序值">
              <el-input-number v-model="form.sort_order" :min="0" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="状态">
              <el-switch v-model="form.is_active" active-text="启用" inactive-text="停用" />
            </el-form-item>
          </el-col>
        </el-row>
        <div v-if="dialogMode === 'edit' && (linked || linkedCounterparties || linkedTemplates)" class="ref-box">
          <div class="ref-title">
            <el-icon><InfoFilled /></el-icon>
            引用信息：{{ linked }} 份合同 · {{ linkedCounterparties }} 个相对方 · {{ linkedTemplates }} 个模板
          </div>
          <div v-if="linked > 0" class="ref-group">
            <span class="ref-label">合同</span>
            <span v-for="c in linkedContracts" :key="c.id" class="ref-chip">
              {{ c.contract_no }} {{ c.title }}
            </span>
            <span v-if="linked > linkedContracts.length" class="tool-hint">等共 {{ linked }} 份</span>
          </div>
          <div v-if="linkedCounterparties > 0" class="ref-group">
            <span class="ref-label">相对方</span>
            <span v-for="cp in counterpartySamples" :key="cp.id" class="ref-chip">{{ cp.name }}</span>
            <span v-if="linkedCounterparties > counterpartySamples.length" class="tool-hint">等共 {{ linkedCounterparties }} 个</span>
          </div>
          <div v-if="linkedTemplates > 0" class="ref-group">
            <span class="ref-label">模板</span>
            <span v-for="tpl in templateSamples" :key="tpl.id" class="ref-chip">{{ tpl.name }}</span>
            <span v-if="linkedTemplates > templateSamples.length" class="tool-hint">等共 {{ linkedTemplates }} 个</span>
          </div>
          <div class="tool-hint ref-tip">
            修改标签名称时，合同标签需勾选下方同步选项；相对方与模板的标签引用会自动同步更新。
          </div>
        </div>
        <el-checkbox v-if="dialogMode === 'edit' && linked" v-model="form.sync_contracts">
          改名后同步更新已关联的 {{ linked }} 份合同的标签引用
        </el-checkbox>
        <div v-if="dialogMode === 'edit' && linked" class="tool-hint" style="margin-top: 6px">
          已在合同中使用该标签，改名必须勾选同步，避免历史标签对不上；仅修改说明等其他信息不受影响。
        </div>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="deleteOpen" title="删除标签" width="480px">
      <el-alert
        type="error"
        :closable="false"
        show-icon
        :title="deleting?.contract_count || deleting?.counterparty_count || deleting?.template_count
          ? `该标签被 ${deleting.contract_count || 0} 份合同、${deleting.counterparty_count || 0} 个相对方、${deleting.template_count || 0} 个模板引用，删除会同时移除这些引用。`
          : '该标签尚未被引用，删除后不可恢复。'"
        style="margin-bottom: 14px"
      />
      <el-checkbox
        v-if="deleting?.contract_count || deleting?.counterparty_count || deleting?.template_count"
        v-model="removeLinks"
      >
        同时移除所有引用（合同、相对方、模板）
      </el-checkbox>
      <template #footer>
        <el-button @click="deleteOpen = false">取消</el-button>
        <el-button type="danger" :loading="busy" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.stat-grid-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
@media (max-width: 900px) {
  .stat-grid-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.ref-box {
  margin-top: 4px;
  padding: 10px 12px;
  border: 1px solid #dbe4f3;
  border-radius: 8px;
  background: #f7f9ff;
  font-size: 12.5px;
}
.ref-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 650;
  color: var(--app-ink);
  margin-bottom: 6px;
}
.ref-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
}
.ref-label { color: var(--app-muted); flex: none; }
.ref-chip {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 999px;
  background: #ffffff;
  border: 1px solid #dbe4f3;
  color: var(--app-ink-soft);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ref-tip { margin-top: 8px; }
</style>
