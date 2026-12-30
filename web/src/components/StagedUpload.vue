<script setup>
/**
 * Independent file uploader: selecting a file uploads it immediately via
 * /api/uploads/staged with a real-time progress bar, returning a token.
 * The parent form only stores tokens and never uploads files on submit.
 */
import { computed, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "../api";
import { formatFileSize } from "../fileNames";
import FileNameEdit from "./FileNameEdit.vue";

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  category: { type: String, required: true }, // sealed_scan | attachment
  rules: { type: Object, default: () => ({}) },
  limit: { type: Number, default: null },
  label: { type: String, default: "选择文件" },
  hint: { type: String, default: "" },
  buttonIcon: { type: String, default: "Upload" },
  disabled: { type: Boolean, default: false },
});
const emit = defineEmits(["update:modelValue", "change"]);

let seq = 0;
const items = reactive([]);
const uploadRef = ref();
const editingUid = ref(null);
const renameSaving = ref(false);

const effectiveLimit = computed(() =>
  props.limit || props.rules.max_count || (props.category === "sealed_scan" ? 9 : 20)
);
const extText = computed(() =>
  (props.rules.extensions || []).map((ext) => String(ext).toUpperCase()).join(" / ")
);
const pendingCount = computed(() => items.filter((item) => item.status === "uploading").length);

function emitTokens() {
  const tokens = items.filter((item) => item.status === "done" && item.token).map((item) => item.token);
  emit("update:modelValue", tokens);
  emit("change", tokens);
}

async function handleUpload(options) {
  const file = options.file;
  if (!file) return;
  const item = reactive({
    uid: `${Date.now()}-${++seq}`,
    name: file.name || "未命名文件",
    size: file.size || 0,
    status: "uploading",
    percent: 0,
    token: "",
    message: "",
  });
  items.push(item);
  const form = new FormData();
  form.append("file", file);
  form.append("file_category", props.category);
  form.append("sort_order", String(items.length));
  try {
    const response = await api.uploadWithProgress(
      "/uploads/staged",
      form,
      (percent) => { item.percent = percent; }
    );
    item.percent = 100;
    item.status = "done";
    item.token = response?.data?.token || "";
    emitTokens();
    options.onSuccess?.(response);
  } catch (error) {
    item.status = "error";
    item.message = error.errors?.join("；") || error.message || "上传失败";
    ElMessage.error(`${item.name}：${item.message}`);
    options.onError?.(error);
  }
}

function onExceed() {
  const unit = props.category === "sealed_scan" ? "个文件" : "个文件";
  ElMessage.warning(
    props.category === "sealed_scan"
      ? `盖章件最多上传 ${effectiveLimit.value} 个文件，请合并或分批上传。`
      : `其他附件最多上传 ${effectiveLimit.value} ${unit}，请分批上传（可在数据字典调整上限）。`
  );
}

async function removeItem(item) {
  const index = items.indexOf(item);
  if (index < 0) return;
  if (item.status === "uploading") return;
  if (item.token) {
    try {
      await api.del(`/uploads/staged/${encodeURIComponent(item.token)}`);
    } catch (error) {
      // Staging cleanup is best-effort; expired tokens are purged server-side.
    }
  }
  items.splice(index, 1);
  if (editingUid.value === item.uid) editingUid.value = null;
  emitTokens();
}

function clear() {
  items.splice(0, items.length);
  editingUid.value = null;
  uploadRef.value?.clearFiles?.();
  emitTokens();
}

async function saveRename(item, newName) {
  if (!item.token) return;
  renameSaving.value = true;
  try {
    const res = await api.patch(
      `/uploads/staged/${encodeURIComponent(item.token)}`,
      { name: String(newName || "").trim() }
    );
    item.name = res?.data?.name || item.name;
    editingUid.value = null;
    ElMessage.success(res?.message || "文件名已更新。");
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    renameSaving.value = false;
  }
}

defineExpose({ clear, pendingCount });
</script>

<template>
  <div class="staged-upload">
    <el-upload
      ref="uploadRef"
      :auto-upload="true"
      :http-request="handleUpload"
      :limit="effectiveLimit"
      :accept="rules.accept || '.pdf,.jpg,.jpeg,.png'"
      :disabled="disabled"
      :show-file-list="false"
      multiple
      :on-exceed="onExceed"
    >
      <el-button :disabled="disabled">
        <el-icon><component :is="buttonIcon" /></el-icon>{{ label }}
      </el-button>
      <template #tip>
        <div class="tool-hint">
          {{ hint }}
          <template v-if="extText">支持 {{ extText }}。</template>
          <template v-if="category === 'attachment' && rules.max_size_mb">
            单文件 ≤ {{ rules.max_size_mb }}MB，最多 {{ effectiveLimit }} 个；每个附件独立保存。
          </template>
          <template v-else>最多 {{ effectiveLimit }} 个。</template>
        </div>
      </template>
    </el-upload>

    <div v-if="items.length" class="staged-list">
      <div v-for="item in items" :key="item.uid" class="staged-row">
        <div v-if="editingUid === item.uid && item.status === 'done'" class="staged-edit">
          <FileNameEdit
            :name="item.name"
            :saving="renameSaving"
            @save="saveRename(item, $event)"
            @cancel="editingUid = null"
          />
        </div>
        <template v-else>
          <div class="staged-row-head">
            <span class="staged-name" :title="item.name">{{ item.name }}</span>
            <span class="staged-size">{{ formatFileSize(item.size) }}</span>
            <span v-if="item.status === 'uploading'" class="staged-status staged-uploading">
              上传中 {{ item.percent }}%
            </span>
            <span v-else-if="item.status === 'done'" class="staged-status staged-done">已上传</span>
            <span v-else class="staged-status staged-error" :title="item.message">上传失败</span>
            <el-button
              v-if="item.status === 'done' && !disabled"
              link
              type="primary"
              @click="editingUid = item.uid"
            >改名</el-button>
            <el-button
              v-if="item.status !== 'uploading'"
              link
              type="danger"
              :disabled="disabled"
              @click="removeItem(item)"
            >
              <el-icon><Delete /></el-icon>
            </el-button>
          </div>
        </template>
        <el-progress
          v-if="item.status === 'uploading'"
          :percentage="item.percent"
          :stroke-width="6"
          :show-text="false"
        />
        <div v-else-if="item.status === 'error'" class="staged-error-text">{{ item.message }}</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.staged-upload { width: 100%; }
.staged-list {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 220px;
  overflow-y: auto;
}
.staged-row {
  border: 1px solid var(--app-line-soft, #f0f3f8);
  border-radius: 8px;
  padding: 6px 10px;
  background: var(--app-surface-soft, #fafbff);
}
.staged-row-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}
.staged-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--app-ink-soft, #475569);
}
.staged-size { color: var(--app-muted, #8492a8); font-size: 11px; }
.staged-status { font-size: 11px; white-space: nowrap; }
.staged-uploading { color: var(--app-primary, #4f46e5); }
.staged-done { color: #15803d; }
.staged-error { color: var(--el-color-danger, #f56c6c); }
.staged-error-text { font-size: 11px; color: var(--el-color-danger, #f56c6c); margin-top: 4px; }
</style>
