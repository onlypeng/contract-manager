<script setup>
import { computed, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, session, loadBootstrap } from "../api";
import { usePermissions } from "../permissions";
import { firstFieldError } from "../validators";
import { useDebounced, useRowBusy, useTableLoader } from "../asyncTable";
import { tagGroupOptions, pruneTagsForGroup } from "../tagOptions";
import DataTable from "../components/DataTable.vue";
import CounterpartyFiles from "../components/CounterpartyFiles.vue";
import CounterpartyFormFiles from "../components/CounterpartyFormFiles.vue";

const router = useRouter();
const rows = ref([]);
const keyword = ref("");
const filters = reactive({ group_name: "", tags: [] });
const { isBusy, run: runRow } = useRowBusy();

const groupOptions = computed(() => (session.meta?.groups || []).filter((g) => g.is_active));
const allTagOptions = computed(() => (session.meta?.tags || []).filter((t) => t.is_active !== false));
const formTagGroups = computed(() => tagGroupOptions(allTagOptions.value, form.group_name));

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const params = new URLSearchParams();
  if (keyword.value.trim()) params.set("keyword", keyword.value.trim());
  if (filters.group_name) params.set("group_name", filters.group_name);
  (filters.tags || []).forEach((tag) => params.append("tags", tag));
  const response = await api.get(`/counterparties?${params}`);
  if (isStale()) return;
  rows.value = response.data.items;
});

const debouncedSearch = useDebounced(() => reload(), 350);
function onKeywordInput() {
  debouncedSearch.run();
}
function reloadNow() {
  debouncedSearch.cancel();
  reload();
}

const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);
const form = reactive({
  id: null, name: "", category: "", group_name: "", tags: [],
  contact_person: "", contact_phone: "",
  email: "", address: "", tax_no: "", bank_name: "", bank_account: "",
  remark: "", is_active: true,
  sync_contracts: false,
});

watch(() => form.group_name, (next) => {
  form.tags = pruneTagsForGroup(form.tags, allTagOptions.value, next);
});
const references = ref({ contracts: 0, active: 0 });
const formTokens = ref([]);
const formExisting = ref([]);
const formDeletedIds = ref([]);
const formRenames = ref({});
const justSaved = ref(false);

function resetFormFiles() {
  formTokens.value = [];
  formExisting.value = [];
  formDeletedIds.value = [];
  formRenames.value = {};
  justSaved.value = false;
}

function discardStagedTokens() {
  if (justSaved.value) return;
  (formTokens.value || []).forEach((item) => {
    api.del(`/uploads/staged/${encodeURIComponent(item.token)}`).catch(() => {});
  });
}

function onDialogVisibleChange(open) {
  if (!open) discardStagedTokens();
  dialogOpen.value = open;
}

const deleteOpen = ref(false);
const deleting = ref(null);
const migrateTo = ref("");

const filesOpen = ref(false);
const activeParty = ref(null);
function openFiles(row) {
  activeParty.value = row;
  filesOpen.value = true;
}
function onFilesChanged() {
  refresh();
}

const { can } = usePermissions();
const canManage = computed(() => can("counterparty:manage"));
const categoryOptions = computed(() => {
  const list = session.meta?.dicts?.counterparty_category || [];
  const active = list.filter((item) => item.is_active !== false && item.is_active !== 0);
  const current = form.category;
  if (current && !active.some((item) => item.value === current)) {
    return [{ value: current, label: `${current}（历史值）`, is_active: 0 }, ...active];
  }
  return active;
});
const otherOptions = computed(() => rows.value.filter((r) => r.id !== deleting.value?.id));

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    id: null, name: "", category: "", group_name: "", tags: [],
    contact_person: "", contact_phone: "",
    email: "", address: "", tax_no: "", bank_name: "", bank_account: "",
    remark: "",
    is_active: true, sync_contracts: false,
  });
  references.value = { contracts: 0, active: 0 };
  resetFormFiles();
  dialogOpen.value = true;
}

async function openEdit(row) {
  await runRow(row, "edit", async () => {
    try {
      const response = await api.get(`/counterparties/${row.id}`);
      const cp = response.data.counterparty;
      dialogMode.value = "edit";
      Object.assign(form, {
        id: cp.id, name: cp.name, category: cp.category || "",
        group_name: cp.group_name || "", tags: [...(cp.tags || [])],
        contact_person: cp.contact_person || "", contact_phone: cp.contact_phone || "",
        email: cp.email || "", address: cp.address || "", tax_no: cp.tax_no || "",
        bank_name: cp.bank_name || "", bank_account: cp.bank_account || "",
        remark: cp.remark || "",
        is_active: Boolean(cp.is_active), sync_contracts: false,
      });
      references.value = response.data.references;
      resetFormFiles();
      formExisting.value = cp.files || [];
      dialogOpen.value = true;
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function save() {
  if (!form.name.trim()) {
    ElMessage.warning("请填写相对方名称");
    return;
  }
  const fieldError = firstFieldError(form);
  if (fieldError) {
    ElMessage.warning(fieldError);
    return;
  }
  busy.value = true;
  try {
    const payload = {
      name: form.name.trim(), category: form.category,
      group_name: form.group_name, tags: form.tags,
      contact_person: form.contact_person,
      contact_phone: form.contact_phone, email: form.email, address: form.address,
      tax_no: form.tax_no, bank_name: form.bank_name,
      bank_account: form.bank_account, remark: form.remark,
      is_active: form.is_active, sync_contracts: form.sync_contracts,
      file_tokens: formTokens.value.map((item) => item.token),
      delete_file_ids: formDeletedIds.value,
      rename_files: formRenames.value,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/counterparties", payload)
      : await api.put(`/counterparties/${form.id}`, payload);
    ElMessage.success(response.message);
    justSaved.value = true;
    dialogOpen.value = false;
    refresh();
    loadBootstrap(true);
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function toggle(row) {
  await runRow(row, "toggle", async () => {
    try {
      const response = await api.post(`/counterparties/${row.id}/toggle`, {});
      row.is_active = response.data?.is_active ?? !row.is_active;
      ElMessage.success(response.message);
      refresh();
      loadBootstrap(true);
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
    ElMessage.warning("该相对方下还有合同，请选择迁移目标");
    return;
  }
  busy.value = true;
  try {
    const response = await api.del(`/counterparties/${deleting.value.id}`, { migrate_to: migrateTo.value });
    ElMessage.success(response.message);
    deleteOpen.value = false;
    rows.value = rows.value.filter((item) => item.id !== deleting.value.id);
    refresh();
    loadBootstrap(true);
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
        <div class="page-heading-title">相对方管理</div>
        <div class="page-heading-sub">维护合作单位及其分组标签，录入合同时自动带出</div>
      </div>
      <div class="page-actions">
        <el-input v-model="keyword" clearable placeholder="搜索名称 / 联系人 / 税号" style="width: 220px" @input="onKeywordInput" @keyup.enter="reloadNow" @clear="reloadNow" />
        <el-select v-model="filters.group_name" clearable placeholder="全部分组" style="width: 150px" @change="reloadNow">
          <el-option v-for="g in groupOptions" :key="g.id" :label="g.name" :value="g.name" />
        </el-select>
        <el-select v-model="filters.tags" multiple collapse-tags collapse-tags-tooltip clearable placeholder="全部标签" style="width: 190px" @change="reloadNow">
          <el-option v-for="t in allTagOptions" :key="t.id" :label="t.label" :value="t.value" />
        </el-select>
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate"><el-icon><Plus /></el-icon>新建相对方</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div><div class="stat-value">{{ rows.length }}</div><div class="stat-label">相对方总数</div></div>
          <div class="stat-icon"><el-icon><OfficeBuilding /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-green">
        <div class="stat-top">
          <div><div class="stat-value">{{ rows.filter((r) => r.is_active).length }}</div><div class="stat-label">已启用</div></div>
          <div class="stat-icon"><el-icon><CircleCheck /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-slate">
        <div class="stat-top">
          <div><div class="stat-value">{{ rows.reduce((s, r) => s + (r.contract_count || 0), 0) }}</div><div class="stat-label">关联合同</div></div>
          <div class="stat-icon"><el-icon><FolderOpened /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-amber">
        <div class="stat-top">
          <div><div class="stat-value">{{ Number(rows.reduce((s, r) => s + (r.amount_sum || 0), 0)).toFixed(0) }}</div><div class="stat-label">合同金额合计</div></div>
          <div class="stat-icon"><el-icon><Money /></el-icon></div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><OfficeBuilding /></el-icon>相对方列表</span>
        <span class="tool-hint">共 {{ rows.length }} 条</span>
      </div>
      <DataTable :loading="loading" :data="rows" empty-text="暂无相对方，可从历史合同导入或手动新建">
        <el-table-column label="名称" min-width="180">
          <template #default="{ row }">
            <strong>{{ row.name }}</strong>
            <div v-if="row.category || row.file_count" class="tool-hint">
              <span v-if="row.category">{{ row.category }}</span>
              <span v-if="row.category && row.file_count"> · </span>
              <span v-if="row.file_count">资质附件 {{ row.file_count }} 份</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="分组" width="120">
          <template #default="{ row }">
            <el-tag v-if="row.group_name" size="small" effect="plain">{{ row.group_name }}</el-tag>
            <span v-else class="tool-hint">—</span>
          </template>
        </el-table-column>
        <el-table-column label="标签" min-width="150">
          <template #default="{ row }">
            <el-tag v-for="t in row.tags || []" :key="t" size="small" type="info" effect="plain" class="tag-chip">{{ t }}</el-tag>
            <span v-if="!(row.tags || []).length" class="tool-hint">—</span>
          </template>
        </el-table-column>
        <el-table-column label="联系人" min-width="120">
          <template #default="{ row }">
            <span>{{ row.contact_person || "-" }}</span>
            <div v-if="row.contact_phone" class="tool-hint">{{ row.contact_phone }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="tax_no" label="税号" min-width="150">
          <template #default="{ row }"><span class="mono">{{ row.tax_no || "-" }}</span></template>
        </el-table-column>
        <el-table-column label="合同数" width="90" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.contract_count }}</span></template>
        </el-table-column>
        <el-table-column label="金额合计" width="130" align="right">
          <template #default="{ row }"><span class="num-strong">{{ Number(row.amount_sum || 0).toFixed(2) }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="260" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openFiles(row)">附件</el-button>
            <el-button link type="primary" @click="router.push({ path: '/contracts', query: { keyword: row.name } })">查看合同</el-button>
            <template v-if="canManage">
              <el-button link type="primary" :loading="isBusy(row, 'edit')" @click="openEdit(row)">编辑</el-button>
              <el-button link :loading="isBusy(row, 'toggle')" :disabled="isBusy(row, 'edit') || isBusy(row, 'toggle')" @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
              <el-button link type="danger" :disabled="isBusy(row)" @click="openDelete(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog
      :model-value="dialogOpen"
      :title="dialogMode === 'create' ? '新建相对方' : '编辑相对方'"
      width="760px"
      @update:model-value="onDialogVisibleChange"
      @closed="resetFormFiles"
    >
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="名称" required>
              <el-input v-model="form.name" maxlength="100" show-word-limit placeholder="公司 / 单位全称" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="类别">
              <el-select v-model="form.category" clearable filterable placeholder="客户 / 供应商 / 合作方" style="width: 100%">
                <el-option
                  v-for="item in categoryOptions"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                  :disabled="item.is_active === 0 || item.is_active === false"
                />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="分组">
              <el-select v-model="form.group_name" clearable filterable placeholder="不分组（通用相对方）" style="width: 100%">
                <el-option v-for="g in groupOptions" :key="g.id" :label="g.name" :value="g.name" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item>
              <template #label>
                标签
                <HintTip content="关联「标签管理」中的标签；新建合同时按分组和标签提前过滤相对方下拉。" />
              </template>
              <el-select
                v-model="form.tags"
                multiple
                collapse-tags
                collapse-tags-tooltip
                clearable
                placeholder="可多选，随分组过滤"
                style="width: 100%"
              >
                <el-option-group
                  v-for="grp in formTagGroups"
                  :key="grp.name || '__none__'"
                  :label="grp.name || '未分组'"
                >
                  <el-option v-for="t in grp.tags" :key="t.value" :label="t.label" :value="t.value" />
                </el-option-group>
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="联系人"><el-input v-model="form.contact_person" placeholder="可选" /></el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="联系电话"><el-input v-model="form.contact_phone" placeholder="可选" /></el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="联系邮箱"><el-input v-model="form.email" placeholder="可选" /></el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="统一社会信用代码"><el-input v-model="form.tax_no" placeholder="可选" /></el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="地址"><el-input v-model="form.address" placeholder="可选" /></el-form-item>
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="开户银行"><el-input v-model="form.bank_name" placeholder="可选" /></el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="银行账号"><el-input v-model="form.bank_account" placeholder="可选" /></el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="备注">
          <el-input v-model="form.remark" type="textarea" :rows="2" placeholder="可选" />
        </el-form-item>
        <el-form-item label="状态">
          <el-switch v-model="form.is_active" active-text="启用" inactive-text="停用" />
        </el-form-item>
        <el-checkbox v-if="dialogMode === 'edit' && references.contracts" v-model="form.sync_contracts">
          改名后同步更新已关联的 {{ references.contracts }} 份合同
        </el-checkbox>
      </el-form>
      <CounterpartyFormFiles
        v-if="canManage"
        :cp-id="form.id"
        :cp-name="form.name"
        :can-manage="canManage"
        v-model:tokens="formTokens"
        v-model:deleted-ids="formDeletedIds"
        v-model:renames="formRenames"
        :existing-files="formExisting"
      />
      <template #footer>
        <el-button @click="onDialogVisibleChange(false)">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <CounterpartyFiles
      v-model="filesOpen"
      :cp-id="activeParty?.id"
      :cp-name="activeParty?.name || ''"
      :can-manage="canManage"
      @changed="onFilesChanged"
    />

    <el-dialog v-model="deleteOpen" title="删除相对方" width="480px">
      <el-alert
        type="error"
        :closable="false"
        show-icon
        :title="deleting?.contract_count
          ? `该相对方关联 ${deleting.contract_count} 份合同，删除前请选择迁移目标。`
          : '该相对方没有关联合同，删除后不可恢复。'"
        style="margin-bottom: 14px"
      />
      <el-form v-if="deleting?.contract_count" label-position="top">
        <el-form-item label="迁移到" required>
          <el-select v-model="migrateTo" placeholder="选择目标相对方" style="width: 100%">
            <el-option label="保留原文本（不修改合同）" value="__none__" />
            <el-option v-for="c in otherOptions" :key="c.id" :label="c.name" :value="String(c.id)" />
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
.tag-chip { margin: 0 4px 3px 0; }
</style>
