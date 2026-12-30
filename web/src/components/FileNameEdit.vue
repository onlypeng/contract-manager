<script setup>
/** Inline display-filename editor; the real extension is appended and locked. */
import { ref, watch } from "vue";
import { splitName } from "../fileNames";

const props = defineProps({
  name: { type: String, default: "" },
  saving: { type: Boolean, default: false },
  placeholder: { type: String, default: "输入新文件名" },
});
const emit = defineEmits(["save", "cancel"]);

const main = ref("");
watch(() => props.name, (value) => {
  main.value = splitName(value).main;
}, { immediate: true });

function submit() {
  const value = main.value.trim();
  if (!value) return;
  emit("save", value);
}
</script>

<template>
  <div class="file-name-edit">
    <el-input
      v-model="main"
      size="small"
      maxlength="120"
      :placeholder="placeholder"
      @keyup.enter="submit"
    >
      <template v-if="splitName(name).ext" #append>.{{ splitName(name).ext }}</template>
    </el-input>
    <el-button size="small" type="primary" :loading="saving" @click="submit">保存</el-button>
    <el-button size="small" @click="emit('cancel')">取消</el-button>
  </div>
</template>

<style scoped>
.file-name-edit { display: flex; align-items: center; gap: 6px; }
.file-name-edit .el-input { flex: 1; min-width: 110px; }
</style>
