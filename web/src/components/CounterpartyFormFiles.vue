<script setup>
/** Qualification attachments inside create/edit counterparty forms.
 *
 * Every upload goes through the user-scoped staging area first, so files can be
 * uploaded, previewed/downloaded, renamed and removed before the counterparty
 * record is saved. Parent collects ``tokens`` / ``deletedIds`` / ``renames``
 * and submits them together with the form; cancelling simply discards them.
 */
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api, download, downloadProtected, openPreview, session } from "../api";
import { canPreviewName, formatFileSize, splitName } from "../fileNames";
import FileNameEdit from "./FileNameEdit.vue";

const props = defineProps({
  cpId: { type: [Number, String], default: null },
  cpName: { type: String, default: "" },
  canManage: { type: Boolean, default: true },
  tokens: { type: Array, default: () => [] },
  existingFiles: { type: Array, default: () => [] },
  deletedIds: { type: Array, default: () => [] },
  renames: { type: Object, default: () => ({}) },
});
const emit = defineEmits([
  "update:tokens", "update:deletedIds", "update:renames",
]);

const rules = computed(() => ({
  max_count: 20,
  max_size_mb: 20,
  max_size_bytes: 20 * 1024 * 1024,
  extensions: [],
  accept: "",
  ...(session.meta?.attachment_rules || {}),
}));
const acceptText = computed(() =>
  (rules.value.extensions || []).map((ext) => ext.toUpperCase()).join(" / ")
);

const uploadFiles = ref([]);
const uploadRemark = ref("");
const uploadRef = ref(null);
const uploading = ref(false);
const uploadPercent = ref(0);
const editingKind = ref(null); // "staged" | "existing"
const editingKey = ref(null);
const renameSaving = ref(false);

const visibleExisting = computed(() =>
  (props.existingFiles || [])
    .filter((row) => !(props.deletedIds || []).includes(row.id))
    .map((row) => {
      const main = props.renames?.[row.id];
      const ext = splitName(row.original_name).ext;
      return {
        ...row,
        display_name: main ? `${String(main).trim()}${ext ? "." + ext : ""}` : row.original_name,
      };
    })
);
const totalCount = computed(() => visibleExisting.value.length + (props.tokens || []).length);

watch(() => props.cpId, () => {
  resetSelection();
  cancelRename();
});

function resetSelection() {
  uploadFiles.value = [];
  uploadRemark.value = "";
  uploadRef.value?.clearFiles?.();
}

function syncUploadFiles(_file, fileList) {
  uploadFiles.value = (fileList || []).map((item) => item.raw).filter(Boolean);
}

function onUploadExceed() {
  ElMessage.warning(`一次最多选择 ${rules.value.max_count} 个附件，请分批上传。`);
}

async function doUpload() {
  const chosen = uploadFiles.value;
  if (!chosen.length) {
    ElMessage.warning("请选择要上传的文件");
    return;
  }
  const tooBig = chosen.find((f) => f.size > rules.value.max_size_bytes);
  if (tooBig) {
    ElMessage.warning(
      `「${tooBig.name}」超过单个附件上限 ${rules.value.max_size_mb}MB（可在数据字典调整）`
    );
    return;
  }
  const remaining = rules.value.max_count - totalCount.value;
  if (chosen.length > remaining) {
    ElMessage.warning(`最多还可选 ${Math.max(0, remaining)} 个附件（可在数据字典调整上限）。`);
    return;
  }
  uploading.value = true;
  uploadPercent.value = 0;
  const added = [];
  try {
    for (let index = 0; index < chosen.length; index += 1) {
      const file = chosen[index];
      const form = new FormData();
      form.append("file", file);
      form.append("file_category", "counterparty");
      form.append("sort_order", String(totalCount.value + added.length));
      if (uploadRemark.value.trim()) form.append("remark", uploadRemark.value.trim());
      const res = await api.uploadWithProgress(
        "/uploads/staged",
        form,
        (percent) => {
          uploadPercent.value = Math.round(((index + percent / 100) / chosen.length) * 100);
        }
      );
      added.push(res.data);
    }
    emit("update:tokens", [...(props.tokens || []), ...added]);
    ElMessage.success(`已暂存 ${added.length} 个资质附件，保存相对方后生效。`);
    resetSelection();
  } catch (error) {
    if (added.length) emit("update:tokens", [...(props.tokens || []), ...added]);
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    uploading.value = false;
    uploadPercent.value = 0;
  }
}

function cancelRename() {
  editingKind.value = null;
  editingKey.value = null;
}

function startStagedRename(item) {
  editingKind.value = "staged";
  editingKey.value = item.token;
}

function startExistingRename(row) {
  editingKind.value = "existing";
  editingKey.value = row.id;
}

async function saveStagedRename(item, newName) {
  renameSaving.value = true;
  try {
    const res = await api.patch(
      `/uploads/staged/${encodeURIComponent(item.token)}`,
      { name: String(newName || "").trim() }
    );
    emit("update:tokens", (props.tokens || []).map((t) =>
      t.token === item.token ? { ...t, name: res.data.name } : t
    ));
    ElMessage.success(res.message);
    cancelRename();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    renameSaving.value = false;
  }
}

function saveExistingRename(row, newName) {
  emit("update:renames", {
    ...(props.renames || {}),
    [row.id]: String(newName || "").trim(),
  });
  cancelRename();
}

async function removeStaged(item) {
  try {
    await api.del(`/uploads/staged/${encodeURIComponent(item.token)}`);
  } catch (_error) {
    // Staging cleanup is best-effort; expired tokens are purged server-side.
  }
  emit("update:tokens", (props.tokens || []).filter((t) => t.token !== item.token));
  if (editingKind.value === "staged" && editingKey.value === item.token) cancelRename();
}

function removeExisting(row) {
  emit("update:deletedIds", [...new Set([...(props.deletedIds || []), row.id])]);
  if (editingKind.value === "existing" && editingKey.value === row.id) cancelRename();
}

function downloadExisting(row) {
  downloadProtected(
    `/counterparties/${props.cpId}/files/${row.id}`,
    `cp:${props.cpId}:${row.id}`
  );
}

async function previewExisting(row) {
  try {
    await openPreview(
      `/counterparties/${props.cpId}/files/${row.id}/view`,
      `cp:${props.cpId}:${row.id}`
    );
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function downloadStaged(item) {
  download(`/uploads/staged/${encodeURIComponent(item.token)}/download`, item.name);
}
</script>

<template>
  <div class="cp-form-files">
    <div v-if="canManage" class="upload-box">
      <div class="upload-row">
        <el-upload
          ref="uploadRef"
          :auto-upload="false"
          multiple
          :limit="rules.max_count"
          :accept="rules.accept"
          :on-change="syncUploadFiles"
          :on-remove="syncUploadFiles"
          :on-exceed="onUploadExceed"
        >
          <el-button :disabled="uploading"><el-icon><FolderOpened /></el-icon>选择文件</el-button>
          <template #tip>
            <div class="tool-hint">
              支持 {{ acceptText }}；单文件 ≤ {{ rules.max_size_mb }}MB，单个相对方最多 {{ rules.max_count }} 个附件。可在「数据字典」调整。
            </div>
          </template>
        </el-upload>
      </div>
      <div class="upload-row upload-actions">
        <el-input
          v-model="uploadRemark"
          placeholder="附件用途 / 备注（可选，如：营业执照、排污许可证）"
          style="max-width: 340px"
        />
        <el-button type="primary" :loading="uploading" @click="doUpload">
          <el-icon><Upload /></el-icon>上传附件
        </el-button>
      </div>
      <div v-if="uploading && uploadPercent > 0" class="upload-progress">
        <div class="tool-hint">正在上传 {{ uploadPercent }}%</div>
        <el-progress :percentage="uploadPercent" :stroke-width="14" :text-inside="true" />
      </div>
    </div>

    <div class="panel" style="margin-top: 12px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Document /></el-icon>资质附件</span>
        <span class="tool-hint">共 {{ totalCount }} 份</span>
      </div>
      <div class="tool-hint" style="margin-bottom: 8px">
        上传后可修改显示文件名，不改变实际文件内容；保存相对方时一并生效，取消则放弃本次改动。
      </div>
      <el-table :data="[...visibleExisting, ...(tokens || [])]" size="small" empty-text="暂无资质附件">
        <el-table-column label="文件名" min-width="240">
          <template #default="{ row }">
            <FileNameEdit
              v-if="editingKind === 'existing' && editingKey === row.id"
              :name="row.original_name"
              :saving="renameSaving"
              @save="saveExistingRename(row, $event)"
              @cancel="cancelRename"
            />
            <FileNameEdit
              v-else-if="editingKind === 'staged' && editingKey === row.token"
              :name="row.name"
              :saving="renameSaving"
              @save="saveStagedRename(row, $event)"
              @cancel="cancelRename"
            />
            <template v-else>
              <div><strong>{{ row.display_name || row.name }}</strong></div>
              <div v-if="row.remark" class="tool-hint">{{ row.remark }}</div>
              <div v-if="row.token" class="tool-hint">待保存</div>
            </template>
          </template>
        </el-table-column>
        <el-table-column label="大小" width="90">
          <template #default="{ row }">{{ formatFileSize(row.file_size ?? row.size) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="220" align="right">
          <template #default="{ row }">
            <template v-if="row.token">
              <el-button link type="primary" @click="downloadStaged(row)">下载</el-button>
              <el-button link type="primary" @click="startStagedRename(row)">改名</el-button>
              <el-button link type="danger" @click="removeStaged(row)">删除</el-button>
            </template>
            <template v-else>
              <el-button v-if="canPreviewName(row.display_name)" link type="primary" @click="previewExisting(row)">查看</el-button>
              <el-button link type="primary" @click="downloadExisting(row)">下载</el-button>
              <el-button link type="primary" @click="startExistingRename(row)">改名</el-button>
              <el-button link type="danger" @click="removeExisting(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<style scoped>
.upload-box {
  border: 1px dashed var(--app-line);
  border-radius: 10px;
  padding: 12px 14px;
  background: var(--app-surface);
}
.upload-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.upload-actions { margin-top: 10px; }
.upload-progress { margin-top: 10px; }
</style>
