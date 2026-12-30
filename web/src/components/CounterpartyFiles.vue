<script setup>
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, downloadProtected, openPreview, session } from "../api";
import { useRowBusy } from "../asyncTable";
import { canPreviewName, formatFileSize, splitName } from "../fileNames";
import FileNameEdit from "./FileNameEdit.vue";

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  cpId: { type: [Number, String], default: null },
  cpName: { type: String, default: "" },
  canManage: { type: Boolean, default: false },
});
const emit = defineEmits(["update:modelValue", "changed"]);

const files = ref([]);
const loading = ref(false);
const uploading = ref(false);
const uploadPercent = ref(0);
const uploadFiles = ref([]);
const uploadRemark = ref("");
const uploadRef = ref(null);
const editingId = ref(null);
const editSaving = ref(false);
const { isBusy, run: runRow } = useRowBusy();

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

function canPreview(row) {
  return canPreviewName(row.original_name);
}

async function load() {
  if (!props.cpId) return;
  loading.value = true;
  try {
    const res = await api.get(`/counterparties/${props.cpId}/files`);
    files.value = res.data?.items || [];
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

watch(
  () => [props.modelValue, props.cpId],
  ([open]) => {
    if (open) {
      cancelRename();
      clearUploadSelection();
      load();
    }
  },
  { immediate: true }
);

function close() {
  emit("update:modelValue", false);
}

function syncUploadFiles(_file, fileList) {
  uploadFiles.value = (fileList || []).map((item) => item.raw).filter(Boolean);
}

function clearUploadSelection() {
  uploadFiles.value = [];
  uploadRemark.value = "";
  uploadRef.value?.clearFiles?.();
}

function onUploadExceed() {
  ElMessage.warning(`一次最多选择 ${rules.value.max_count} 个附件，请分批上传。`);
}

async function doUpload() {
  if (!uploadFiles.value.length) {
    ElMessage.warning("请选择要上传的文件");
    return;
  }
  const tooBig = uploadFiles.value.find((f) => f.size > rules.value.max_size_bytes);
  if (tooBig) {
    ElMessage.warning(
      `「${tooBig.name}」超过单个附件上限 ${rules.value.max_size_mb}MB（可在数据字典调整）`
    );
    return;
  }
  uploading.value = true;
  uploadPercent.value = 0;
  try {
    const form = new FormData();
    uploadFiles.value.forEach((file) => form.append("file", file));
    if (uploadRemark.value.trim()) form.append("remark", uploadRemark.value.trim());
    const res = await api.uploadWithProgress(
      `/counterparties/${props.cpId}/files`, form,
      (percent) => { uploadPercent.value = percent; }
    );
    ElMessage.success(res.message || "资质附件已上传。");
    clearUploadSelection();
    await load();
    emit("changed");
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    uploading.value = false;
    uploadPercent.value = 0;
  }
}

function startRename(row) {
  editingId.value = row.id;
}

function cancelRename() {
  editingId.value = null;
}

async function saveRename(row, newName) {
  editSaving.value = true;
  try {
    const res = await api.patch(`/counterparties/${props.cpId}/files/${row.id}`, {
      name: String(newName || "").trim(),
    });
    ElMessage.success(res.message);
    cancelRename();
    await load();
    emit("changed");
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    editSaving.value = false;
  }
}

function downloadFile(row) {
  downloadProtected(
    `/counterparties/${props.cpId}/files/${row.id}`,
    `cp:${props.cpId}:${row.id}`
  );
}

async function previewFile(row) {
  try {
    await openPreview(
      `/counterparties/${props.cpId}/files/${row.id}/view`,
      `cp:${props.cpId}:${row.id}`
    );
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function deleteFile(row) {
  try {
    await ElMessageBox.confirm(
      `删除后「${row.original_name}」将从资质附件列表中隐藏。`,
      "删除附件",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (_error) {
    return;
  }
  await runRow(row, "remove", async () => {
    try {
      const res = await api.del(`/counterparties/${props.cpId}/files/${row.id}`);
      ElMessage.success(res.message);
      await load();
      emit("changed");
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="`资质附件 · ${cpName}`"
    width="760px"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="tool-hint" style="margin-bottom: 12px">
      存放对方营业执照、资质证书、授权书等文件。上传后可修改显示文件名，不改变实际文件内容；文件类型与大小沿用「数据字典」中的附件规则。
    </div>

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
          <el-button><el-icon><FolderOpened /></el-icon>选择文件</el-button>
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
        <span class="panel-title"><el-icon><Document /></el-icon>已上传文件</span>
        <span class="tool-hint">共 {{ files.length }} 份</span>
      </div>
      <el-table :data="files" v-loading="loading" size="small" empty-text="暂无资质附件">
        <el-table-column label="文件名" min-width="230">
          <template #default="{ row }">
            <template v-if="editingId === row.id">
              <FileNameEdit
                :name="row.original_name"
                :saving="editSaving"
                @save="saveRename(row, $event)"
                @cancel="cancelRename"
              />
            </template>
            <template v-else>
              <div><strong>{{ row.original_name }}</strong></div>
              <div v-if="row.remark" class="tool-hint">{{ row.remark }}</div>
            </template>
          </template>
        </el-table-column>
        <el-table-column label="大小" width="90">
          <template #default="{ row }">{{ formatFileSize(row.file_size) }}</template>
        </el-table-column>
        <el-table-column label="上传人" width="100">
          <template #default="{ row }">{{ row.uploader_name || "-" }}</template>
        </el-table-column>
        <el-table-column label="上传时间" width="150">
          <template #default="{ row }">{{ row.uploaded_at || "-" }}</template>
        </el-table-column>
        <el-table-column label="操作" width="230" align="right">
          <template #default="{ row }">
            <el-button v-if="canPreview(row)" link type="primary" @click="previewFile(row)">查看</el-button>
            <el-button link type="primary" @click="downloadFile(row)">下载</el-button>
            <template v-if="canManage && editingId !== row.id">
              <el-button link type="primary" @click="startRename(row)">改名</el-button>
              <el-button link type="danger" :loading="isBusy(row, 'remove')" @click="deleteFile(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <template #footer>
      <el-button @click="close">关闭</el-button>
    </template>
  </el-dialog>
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
