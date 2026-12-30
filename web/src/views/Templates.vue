<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, download, fetchBlob, loadBootstrap, session } from "../api";
import { usePermissions } from "../permissions";
import { useDebounced, useRowBusy, useTableLoader } from "../asyncTable";
import { tagGroupOptions, pruneTagsForGroup } from "../tagOptions";
import { splitName } from "../fileNames";
import DataTable from "../components/DataTable.vue";
import FileNameEdit from "../components/FileNameEdit.vue";

const router = useRouter();
const rows = ref([]);
const { isBusy, run: runRow } = useRowBusy();
const tableRef = ref(null);
const dialogOpen = ref(false);
const editing = ref(null);
const busy = ref(false);
const uploadPercent = ref(0);
const file = ref(null);
const filters = reactive({ keyword: "", contract_type: "", group_name: "", tags: [] });
const form = reactive({ name: "", contract_type: "", group_name: "", tags: [], file_name: "" });
const editingFileNameId = ref(null);
const renameFileSaving = ref(false);

const groupOptions = computed(() => (session.meta?.groups || []).filter((g) => g.is_active));
const allTagOptions = computed(() => (session.meta?.tags || []).filter((t) => t.is_active !== false));
const formTagGroups = computed(() => tagGroupOptions(allTagOptions.value, form.group_name));

watch(() => form.group_name, (next) => {
  form.tags = pruneTagsForGroup(form.tags, allTagOptions.value, next);
});

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const params = new URLSearchParams();
  if (filters.keyword.trim()) params.set("keyword", filters.keyword.trim());
  if (filters.contract_type) params.set("contract_type", filters.contract_type);
  if (filters.group_name) params.set("group_name", filters.group_name);
  (filters.tags || []).forEach((tag) => params.append("tags", tag));
  const response = await api.get(`/templates?${params}`);
  if (isStale()) return;
  rows.value = response.data.items;
});

const debouncedSearch = useDebounced(() => {
  tableRef.value?.resetPage();
  reload();
}, 350);
function onKeywordInput() {
  debouncedSearch.run();
}
function reloadNow() {
  debouncedSearch.cancel();
  tableRef.value?.resetPage();
  reload();
}

const types = computed(() => session.meta?.dicts?.contract_type || []);
const { can } = usePermissions();
const canManage = computed(() => can("template:manage"));
const typeLabel = (value) => types.value.find((t) => t.value === value)?.label || value;

const fieldDialog = ref(false);
const fieldRows = ref([]);
const fieldTitle = ref("");
const fieldReason = ref("");
const fieldLoading = ref(false);
const fieldSaving = ref(false);
const fieldTemplateId = ref(null);
// Names of fields the template requires when a contract is created.
const fieldRequired = ref([]);

const kindLabel = {
  text: "文本",
  textarea: "多行文本",
  date: "日期",
  number: "数字",
  select: "下拉",
  table: "动态表格",
};

async function showFields(row) {
  fieldTitle.value = row.name;
  fieldRows.value = [];
  fieldReason.value = "";
  fieldRequired.value = [];
  fieldTemplateId.value = row.id;
  fieldDialog.value = true;
  fieldLoading.value = true;
  try {
    const response = await api.get(`/templates/${row.id}/fields`);
    fieldRows.value = response.data.items || [];
    fieldReason.value = response.data.reason || "";
    fieldRequired.value = response.data.required_fields || [];
  } catch (error) {
    fieldReason.value = error.message || "识别失败。";
  } finally {
    fieldLoading.value = false;
  }
}

async function saveRequiredFields() {
  if (!fieldTemplateId.value) return;
  fieldSaving.value = true;
  try {
    const response = await api.put(
      `/templates/${fieldTemplateId.value}/required-fields`,
      { fields: fieldRequired.value }
    );
    ElMessage.success(response.message || "必填设置已保存。");
    fieldRows.value = fieldRows.value.map((field) => ({
      ...field,
      required: fieldRequired.value.includes(field.name),
    }));
  } catch (error) {
    ElMessage.error(error.message || "保存失败。");
  } finally {
    fieldSaving.value = false;
  }
}

function markAllRequired(value) {
  fieldRequired.value = value ? fieldRows.value.map((field) => field.name) : [];
}

function openUpload() {
  editing.value = null;
  // Reuse the list filter so uploading into "服务协议" does not ask twice.
  Object.assign(form, {
    name: "", contract_type: filters.contract_type || "",
    group_name: filters.group_name || "", tags: [...(filters.tags || [])],
    file_name: "",
  });
  file.value = null;
  dialogOpen.value = true;
}

function openEdit(row) {
  editing.value = row;
  Object.assign(form, {
    name: row.name, contract_type: row.contract_type,
    group_name: row.group_name || "", tags: [...(row.tags || [])],
    file_name: row.original_name || "",
  });
  file.value = null;
  dialogOpen.value = true;
}

function onPick(selected) {
  file.value = selected.raw || null;
  // The file name is almost always a good template name — save one input.
  if (!form.name.trim() && selected.name) {
    form.name = splitName(selected.name).main;
  }
  if (selected.name && (!form.file_name.trim() || editing.value?.original_name === form.file_name.trim())) {
    form.file_name = selected.name;
  }
  return false;
}

async function renameTemplateFile(row, newName) {
  renameFileSaving.value = true;
  try {
    const res = await api.patch(`/templates/${row.id}/rename`, {
      name: String(newName || "").trim(),
    });
    ElMessage.success(res.message);
    editingFileNameId.value = null;
    refresh();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    renameFileSaving.value = false;
  }
}

// Jump straight from reviewing fields to drafting a contract.
function useTemplate() {
  const id = fieldTemplateId.value;
  fieldDialog.value = false;
  if (id) router.push({ path: "/contracts/new", query: { template: id } });
}

async function save() {
  const fieldError = firstFieldError(form, { name: "模板名称" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!form.name.trim() || !form.contract_type) {
    ElMessage.warning("请填写模板名称并选择合同类型");
    return;
  }
  if (!editing.value && !file.value) {
    ElMessage.warning("请选择模板文件");
    return;
  }
  busy.value = true;
  uploadPercent.value = 0;
  try {
    const payload = new FormData();
    payload.append("name", form.name.trim());
    payload.append("contract_type", form.contract_type);
    payload.append("group_name", form.group_name || "");
    (form.tags || []).forEach((tag) => payload.append("tags", tag));
    if (form.file_name.trim()) payload.append("file_name", form.file_name.trim());
    if (file.value) payload.append("file", file.value);
    const isEdit = Boolean(editing.value);
    const response = await api.uploadWithProgress(
      isEdit ? `/templates/${editing.value.id}` : "/templates",
      payload,
      (p) => { uploadPercent.value = p; },
      isEdit ? "PUT" : "POST"
    );
    ElMessage.success(response.message);
    dialogOpen.value = false;
    const createdId = isEdit ? null : (response.data?.id || null);
    const createdName = form.name.trim();
    refresh();
    loadBootstrap(true);
    if (createdId) {
      // One continuous flow: upload -> confirm fields -> mark required.
      await showFields({ id: createdId, name: createdName });
    }
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
    uploadPercent.value = 0;
  }
}

async function toggle(row) {
  await runRow(row, "toggle", async () => {
    try {
      const response = await api.post(`/templates/${row.id}/toggle`, {});
      row.is_active = response.data?.is_active ?? !row.is_active;
      ElMessage.success(response.message);
      refresh();
      loadBootstrap(true);
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `删除模板「${row.name}」？引用它的合同将解除关联，此操作不可撤销。`,
      "删除模板",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "remove", async () => {
    try {
      const response = await api.del(`/templates/${row.id}`);
      ElMessage.success(response.message);
      rows.value = rows.value.filter((item) => item.id !== row.id);
      refresh();
      loadBootstrap(true);
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

function downloadTemplate(row) {
  download(`/templates/${row.id}/download`, row.original_name);
}

// ---- 模板预览：原始文件由排版引擎转 PDF，在弹窗内嵌显示 ------------------
const previewOpen = ref(false);
const previewLoading = ref(false);
const previewUrl = ref("");
const previewTitle = ref("");
const previewRow = ref(null);

function releasePreviewUrl() {
  if (previewUrl.value) {
    URL.revokeObjectURL(previewUrl.value);
    previewUrl.value = "";
  }
}

async function previewTemplate(row) {
  if (!row) return;
  previewRow.value = row;
  previewTitle.value = row.name;
  previewOpen.value = true;
  previewLoading.value = true;
  releasePreviewUrl();
  try {
    const blob = await fetchBlob(`/templates/${row.id}/preview-source/pdf`, {});
    previewUrl.value = URL.createObjectURL(blob);
  } catch (error) {
    ElMessage.error(error.message || "生成模板预览失败。");
    previewOpen.value = false;
  } finally {
    previewLoading.value = false;
  }
}

function openPreviewInNewTab() {
  if (previewUrl.value) window.open(previewUrl.value, "_blank");
}

function downloadPreviewPdf() {
  if (!previewUrl.value || !previewRow.value) return;
  const link = document.createElement("a");
  link.href = previewUrl.value;
  link.download = `${previewRow.value.name}（模板预览）.pdf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">模板管理</div>
        <div class="page-heading-sub">维护合同正文模板并关联分组与标签</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="can('template:read')" @click="$router.push('/templates/guide')"><el-icon><QuestionFilled /></el-icon>模板制作说明</el-button>
        <el-button v-if="canManage" type="primary" @click="openUpload"><el-icon><UploadFilled /></el-icon>上传模板</el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Files /></el-icon>已有模板</span>
        <span class="tool-hint">共 {{ rows.length }} 个</span>
      </div>
      <div class="panel-body filter-bar">
        <el-input v-model="filters.keyword" placeholder="搜索名称或文件名" clearable style="width: 220px" @input="onKeywordInput" @keyup.enter="reloadNow" />
        <el-select v-model="filters.contract_type" placeholder="全部合同类型" clearable style="width: 180px" @change="reloadNow">
          <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
        </el-select>
        <el-select v-model="filters.group_name" placeholder="全部分组" clearable style="width: 150px" @change="reloadNow">
          <el-option v-for="g in groupOptions" :key="g.id" :label="g.name" :value="g.name" />
        </el-select>
        <el-select v-model="filters.tags" multiple collapse-tags collapse-tags-tooltip placeholder="按标签过滤" clearable style="width: 190px" @change="reloadNow">
          <el-option v-for="t in allTagOptions" :key="t.id" :label="t.label" :value="t.value" />
        </el-select>
        <el-button type="primary" :loading="loading" @click="reloadNow"><el-icon><Search /></el-icon>查询</el-button>
      </div>
      <DataTable ref="tableRef" :data="rows" :loading="loading" empty-text="暂无模板">
        <el-table-column prop="name" label="名称" min-width="170">
          <template #default="{ row }"><strong>{{ row.name }}</strong></template>
        </el-table-column>
        <el-table-column label="合同类型" width="140">
          <template #default="{ row }">{{ typeLabel(row.contract_type) }}</template>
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
        <el-table-column label="文件名" min-width="200">
          <template #default="{ row }">
            <FileNameEdit
              v-if="editingFileNameId === row.id"
              :name="row.original_name"
              :saving="renameFileSaving"
              @save="renameTemplateFile(row, $event)"
              @cancel="editingFileNameId = null"
            />
            <template v-else>
              <div :title="row.original_name" class="file-name-text">{{ row.original_name }}</div>
              <el-button v-if="canManage" link type="primary" size="small" @click="editingFileNameId = row.id">改名</el-button>
            </template>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="creator_name" label="上传人" width="105">
          <template #default="{ row }">{{ row.creator_name || "-" }}</template>
        </el-table-column>
        <el-table-column prop="created_at" label="上传时间" width="165" />
        <el-table-column label="操作" width="450" align="right">
          <template #default="{ row }">
            <el-button
              v-if="can('contract:create')"
              link
              type="primary"
              :disabled="!row.is_active"
              @click="$router.push({ path: '/contracts/new', query: { template: row.id } })"
            >
              新建合同
            </el-button>
            <el-button link type="primary" @click="previewTemplate(row)">预览</el-button>
            <el-button link type="primary" @click="downloadTemplate(row)">下载</el-button>
            <el-button link type="primary" @click="showFields(row)">字段</el-button>
            <template v-if="canManage">
              <el-button link @click="openEdit(row)">编辑</el-button>
              <el-button link @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
              <el-button link type="danger" @click="remove(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog v-model="dialogOpen" :title="editing ? '编辑模板' : '上传模板'" width="520px">
      <el-form label-position="top">
        <el-form-item label="模板名称" required>
          <el-input v-model="form.name" placeholder="例如：标准服务协议模板" />
        </el-form-item>
        <el-form-item label="适用合同类型" required>
          <el-select v-model="form.contract_type" placeholder="请选择" style="width: 100%" :disabled="Boolean(editing)">
            <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
            <el-option v-if="editing && !types.some((t) => t.value === editing.contract_type)" :label="editing.contract_type + '（历史值）'" :value="editing.contract_type" />
          </el-select>
          <div v-if="editing" class="tool-hint">合同类型创建后不可修改，如需调整请新建模板</div>
        </el-form-item>
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="分组">
              <el-select v-model="form.group_name" clearable filterable placeholder="不分组（通用模板）" style="width: 100%">
                <el-option v-for="g in groupOptions" :key="g.id" :label="g.name" :value="g.name" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item>
              <template #label>
                标签
                <HintTip content="关联「标签管理」中的标签；新建合同时按分组和标签提前过滤模板下拉。" />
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
        <el-form-item :label="editing ? '替换文件（可选）' : '模板文件'" :required="!editing">
          <el-upload :auto-upload="false" :limit="1" accept=".pdf,.doc,.docx" :on-change="onPick">
            <el-button><el-icon><FolderOpened /></el-icon>选择文件</el-button>
            <template #tip>
              <div class="tool-hint">
                仅支持 PDF / DOC / DOCX{{ editing ? `；留空则保留原文件「${editing.original_name}」` : "" }}。
              </div>
            </template>
          </el-upload>
        </el-form-item>
        <el-form-item label="文件名（可改名）">
          <el-input v-model="form.file_name" placeholder="上传后显示的文件名，扩展名保持不变" />
          <div class="tool-hint">只修改展示文件名，不改变实际文件内容与格式。</div>
        </el-form-item>
        <div v-if="busy && uploadPercent > 0" class="upload-progress">
          <div class="upload-progress-label">正在上传 {{ uploadPercent }}%</div>
          <el-progress :percentage="uploadPercent" :stroke-width="16" :text-inside="true" />
        </div>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">{{ editing ? "保存" : "确认上传" }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="fieldDialog" :title="`模板字段：${fieldTitle}`" width="520px">
      <div v-loading="fieldLoading">
        <el-alert v-if="fieldReason" type="warning" :closable="false" show-icon :title="fieldReason" style="margin-bottom: 12px" />
        <template v-if="fieldRows.length">
          <div class="tool-hint" style="margin-bottom: 10px">
            共识别到 {{ fieldRows.length }} 个填写字段。勾选「必填」的字段在创建合同时必须填写，否则无法保存。
          </div>
          <div class="field-tools">
            <el-button link type="primary" @click="markAllRequired(true)">全选必填</el-button>
            <el-button link @click="markAllRequired(false)">全部取消</el-button>
            <span class="tool-hint">已设必填 {{ fieldRequired.length }} 个</span>
          </div>
          <DataTable :data="fieldRows" :auto-height="false" :paginated="false" size="small" border max-height="320">
            <el-table-column label="必填" width="64" align="center">
              <template #default="{ row }">
                <el-checkbox v-model="fieldRequired" :value="row.name" />
              </template>
            </el-table-column>
            <el-table-column prop="name" label="字段名" min-width="120" />
            <el-table-column label="列" min-width="150">
              <template #default="{ row }">
                <span class="tool-hint">{{ (row.columns || []).join("、") || "—" }}</span>
              </template>
            </el-table-column>
            <el-table-column label="控件" width="100">
              <template #default="{ row }">{{ kindLabel[row.kind] || row.kind }}</template>
            </el-table-column>
          </DataTable>
        </template>
        <el-empty v-else-if="!fieldReason" description="未识别到占位符" />
      </div>
      <template #footer>
        <el-button @click="fieldDialog = false">关闭</el-button>
        <el-button v-if="fieldRows.length && can('contract:create')" @click="useTemplate">用此模板新建合同</el-button>
        <el-button
          v-if="fieldRows.length && canManage"
          type="primary"
          :loading="fieldSaving"
          @click="saveRequiredFields"
        >
          保存必填设置
        </el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="previewOpen"
      :title="`模板预览：${previewTitle}`"
      width="min(920px, 94vw)"
      destroy-on-close
      @closed="releasePreviewUrl"
    >
      <div class="tpl-preview-toolbar">
        <span class="tool-hint">按排版引擎渲染原模板（与 WPS 打开一致），<span v-pre>{{字段}}</span> 占位符保持原样</span>
        <div class="tpl-preview-buttons">
          <el-button link type="primary" :disabled="!previewUrl" @click="openPreviewInNewTab">
            <el-icon><View /></el-icon>新窗口打开
          </el-button>
          <el-button link type="primary" :disabled="!previewUrl" @click="downloadPreviewPdf">
            <el-icon><Download /></el-icon>下载 PDF
          </el-button>
        </div>
      </div>
      <iframe v-if="previewUrl" :src="previewUrl" class="tpl-preview-frame" title="模板预览" />
      <el-skeleton v-else :rows="12" animated />
    </el-dialog>
  </div>
</template>

<style scoped>
.upload-progress { margin: 6px 0 2px; }
.file-name-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.upload-progress-label { font-size: 12px; color: var(--app-muted); margin-bottom: 6px; }
.field-tags { display: flex; flex-wrap: wrap; gap: 8px; }
.tag-chip { margin: 0 4px 3px 0; }
.field-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.tpl-preview-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.tpl-preview-buttons { display: flex; gap: 12px; }
.tpl-preview-frame {
  width: 100%;
  height: 70vh;
  min-height: 420px;
  border: 1px solid var(--app-line, #e8ebf2);
  border-radius: 10px;
  background: #fff;
}
@media (max-width: 768px) {
  .tpl-preview-frame { height: 60vh; min-height: 320px; }
}
</style>
