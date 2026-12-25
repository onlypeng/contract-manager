<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox, ElNotification } from "element-plus";
import { api } from "../api";
import { usePermissions } from "../permissions";
import { useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const router = useRouter();
const rows = ref([]);
const { isBusy, run: runRow } = useRowBusy();
const unassigned = ref({ total: 0, amount_sum: 0 });
const allGroups = ref([]);

const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);
const form = reactive({ id: null, name: "", description: "", is_active: true, sort_order: 0 });
const linked = ref(0);
const linkedTags = ref(0);
const linkedCounterparties = ref(0);
const linkedTemplates = ref(0);
const contractSamples = ref([]);
const tagSamples = ref([]);
const counterpartySamples = ref([]);
const templateSamples = ref([]);

const deleteOpen = ref(false);
const deleting = ref(null);
const migrateTo = ref("");

const { can } = usePermissions();
const canManage = computed(() => can("group:manage"));
const canGroupSummary = computed(() => can("group:read"));

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/groups");
  if (isStale()) return;
  rows.value = response.data.items;
  unassigned.value = response.data.unassigned;
  allGroups.value = response.data.all_groups;
});

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, { id: null, name: "", description: "", is_active: true, sort_order: 0 });
  linked.value = 0;
  linkedTags.value = 0;
  linkedCounterparties.value = 0;
  linkedTemplates.value = 0;
  contractSamples.value = [];
  tagSamples.value = [];
  counterpartySamples.value = [];
  templateSamples.value = [];
  dialogOpen.value = true;
}

async function openEdit(row) {
  await runRow(row, "edit", async () => {
    try {
      const response = await api.get(`/groups/${row.id}`);
      const group = response.data.group;
      dialogMode.value = "edit";
      Object.assign(form, {
        id: group.id,
        name: group.name,
        description: group.description || "",
        is_active: Boolean(group.is_active),
        sort_order: group.sort_order || 0,
      });
      linked.value = response.data.linked || 0;
      linkedTags.value = response.data.linked_tags || 0;
      linkedCounterparties.value = response.data.linked_counterparties || 0;
      linkedTemplates.value = response.data.linked_templates || 0;
      contractSamples.value = response.data.contract_samples || [];
      tagSamples.value = response.data.tag_samples || [];
      counterpartySamples.value = response.data.counterparty_samples || [];
      templateSamples.value = response.data.template_samples || [];
      dialogOpen.value = true;
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function save() {
  const fieldError = firstFieldError(form, { name: "分组名称" }, { name: 50 });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!form.name.trim()) {
    ElMessage.warning("请填写分组名称");
    return;
  }
  busy.value = true;
  try {
    const payload = {
      name: form.name.trim(),
      description: form.description,
      is_active: form.is_active,
      sort_order: Number(form.sort_order) || 0,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/groups", payload)
      : await api.put(`/groups/${form.id}`, payload);
    const data = response.data || {};
    if (data.renamed && (data.synced || data.synced_tags || data.synced_counterparties || data.synced_templates)) {
      ElNotification.success({ title: "分组已更新并同步引用项", message: response.message, duration: 4500 });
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
      const response = await api.post(`/groups/${row.id}/toggle`, {});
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
  migrateTo.value = "";
  deleteOpen.value = true;
}

async function confirmDelete() {
  if (!deleting.value) return;
  if (deleting.value.contract_count && !migrateTo.value) {
    ElMessage.warning("请选择迁移目标");
    return;
  }
  busy.value = true;
  try {
    const response = await api.del(`/groups/${deleting.value.id}`, { migrate_to: migrateTo.value });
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
        <div class="page-heading-title">分组管理</div>
        <div class="page-heading-sub">统一维护合同分组，联动标签、相对方与模板</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canGroupSummary" @click="router.push('/groups/summary')"><el-icon><DataAnalysis /></el-icon>分组汇总</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate"><el-icon><Plus /></el-icon>新建分组</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div><div class="stat-value">{{ rows.length }}</div><div class="stat-label">分组总数</div></div>
          <div class="stat-icon"><el-icon><Collection /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-green">
        <div class="stat-top">
          <div><div class="stat-value">{{ rows.filter((g) => g.is_active).length }}</div><div class="stat-label">已启用</div></div>
          <div class="stat-icon"><el-icon><CircleCheck /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-slate">
        <div class="stat-top">
          <div><div class="stat-value">{{ unassigned.total || 0 }}</div><div class="stat-label">未分组合同</div></div>
          <div class="stat-icon"><el-icon><Inbox /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-amber">
        <div class="stat-top">
          <div><div class="stat-value">{{ Number(unassigned.amount_sum || 0).toFixed(2) }}</div><div class="stat-label">未分组金额</div></div>
          <div class="stat-icon"><el-icon><Money /></el-icon></div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Collection /></el-icon>分组列表</span>
        <span class="tool-hint">共 {{ rows.length }} 个分组</span>
      </div>
      <DataTable :loading="loading" :data="rows" empty-text="暂无分组">
        <el-table-column label="分组名称" min-width="160">
          <template #default="{ row }">
            <strong>{{ row.name }}</strong>
            <div v-if="row.description" class="tool-hint">{{ row.description }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="合同数" width="80" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.contract_count }}</span></template>
        </el-table-column>
        <el-table-column label="标签数" width="80" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.tag_count || 0 }}</span></template>
        </el-table-column>
        <el-table-column label="进行中" width="90" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.active_count || 0 }}</span></template>
        </el-table-column>
        <el-table-column label="外部合同" width="100" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.external_count || 0 }}</span></template>
        </el-table-column>
        <el-table-column label="金额合计" width="130" align="right">
          <template #default="{ row }"><span class="num-strong">{{ Number(row.amount_sum || 0).toFixed(2) }}</span></template>
        </el-table-column>
        <el-table-column label="操作" width="200" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push({ path: '/contracts', query: { group_name: row.name } })">查看</el-button>
            <template v-if="canManage">
              <el-button link type="primary" :loading="isBusy(row, 'edit')" @click="openEdit(row)">编辑</el-button>
              <el-button link :loading="isBusy(row, 'toggle')" :disabled="isBusy(row, 'edit') || isBusy(row, 'toggle')" @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
              <el-button link type="danger" :disabled="isBusy(row)" @click="openDelete(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </DataTable>

      <div class="unassigned-row">
        <div><strong>未分组</strong><span class="tool-hint" style="margin-left: 8px">尚未归属任何分组的合同</span></div>
        <div>
          <span class="num-strong">{{ unassigned.total || 0 }}</span> 份 ·
          <span class="num-strong">{{ Number(unassigned.amount_sum || 0).toFixed(2) }}</span> 元
          <el-button link type="primary" @click="router.push({ path: '/contracts', query: { group_name: '__none__' } })">查看</el-button>
        </div>
      </div>
    </div>

    <el-dialog v-model="dialogOpen" :title="dialogMode === 'create' ? '新建分组' : '编辑分组'" width="520px">
      <el-form label-position="top">
        <el-form-item label="分组名称" required>
          <el-input v-model="form.name" maxlength="50" show-word-limit placeholder="例如：华东区 / 云服务业务线" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="2" placeholder="可选" />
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
        <div v-if="dialogMode === 'edit' && (linked || linkedTags || linkedCounterparties || linkedTemplates)" class="ref-box">
          <div class="ref-title">
            <el-icon><InfoFilled /></el-icon>
            引用信息：{{ linked }} 份合同 · {{ linkedTags }} 个标签 · {{ linkedCounterparties }} 个相对方 · {{ linkedTemplates }} 个模板
          </div>
          <div v-if="linked > 0" class="ref-group">
            <span class="ref-label">合同</span>
            <span v-for="c in contractSamples" :key="c.id" class="ref-chip">
              {{ c.contract_no }} {{ c.title }}
            </span>
            <span v-if="linked > contractSamples.length" class="tool-hint">等共 {{ linked }} 份</span>
          </div>
          <div v-if="linkedTags > 0" class="ref-group">
            <span class="ref-label">标签</span>
            <span v-for="t in tagSamples" :key="t.id" class="ref-chip">{{ t.name }}</span>
            <span v-if="linkedTags > tagSamples.length" class="tool-hint">等共 {{ linkedTags }} 个</span>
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
            修改分组名称后，系统会自动同步更新以上合同、标签、相对方与模板的分组引用。
          </div>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="deleteOpen" title="删除分组" width="480px">
      <el-alert
        type="error"
        :closable="false"
        show-icon
        :title="deleting?.contract_count || deleting?.tag_count || deleting?.counterparty_count || deleting?.template_count
          ? `该分组下还有 ${deleting.contract_count || 0} 份合同、${deleting.tag_count || 0} 个标签、${deleting.counterparty_count || 0} 个相对方、${deleting.template_count || 0} 个模板，删除前请选择迁移目标。`
          : '该分组下没有引用项，删除后不可恢复。'"
        style="margin-bottom: 14px"
      />
      <el-form v-if="deleting?.contract_count || deleting?.tag_count" label-position="top">
        <el-form-item label="迁移到" :required="Boolean(deleting?.contract_count)">
          <el-select v-model="migrateTo" placeholder="选择目标分组" style="width: 100%">
            <el-option label="未分组" value="__none__" />
            <el-option
              v-for="g in allGroups.filter((item) => item.id !== deleting.id)"
              :key="g.id"
              :label="g.name"
              :value="String(g.id)"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="deleteOpen = false">取消</el-button>
        <el-button type="danger" :loading="busy" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.unassigned-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-top: 1px solid var(--app-line-soft);
  background: #f8fafc;
  font-size: 13px;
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
