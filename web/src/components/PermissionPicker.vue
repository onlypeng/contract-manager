<script setup>
import { computed } from "vue";
import { session } from "../api";

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  disabled: { type: Boolean, default: false },
});
const emit = defineEmits(["update:modelValue"]);

const groups = computed(() => session.meta?.permission_catalog || []);

function stateOf(key) {
  const rules = props.modelValue || [];
  if (rules.includes(`!${key}`)) return "deny";
  if (rules.includes(key)) return "allow";
  return "";
}

function setItem(key, value) {
  const next = (props.modelValue || []).filter(
    (entry) => entry !== key && entry !== `!${key}`
  );
  if (value === "allow") next.push(key);
  else if (value === "deny") next.push(`!${key}`);
  emit("update:modelValue", next);
}

function setGroup(group, value) {
  const keys = group.items.map((item) => item.key);
  const next = (props.modelValue || []).filter(
    (entry) => !keys.includes(entry.replace(/^!/, ""))
  );
  if (value === "allow") next.push(...keys);
  else if (value === "deny") next.push(...keys.map((key) => `!${key}`));
  emit("update:modelValue", next);
}

function stateClass(key) {
  const state = stateOf(key);
  if (state === "allow") return "is-allow";
  if (state === "deny") return "is-deny";
  return "";
}
</script>

<template>
  <div class="perm-picker">
    <div v-for="group in groups" :key="group.key" class="perm-group">
      <div class="perm-group-head">
        <div class="perm-group-title">
          <strong>{{ group.label }}</strong>
          <span class="tool-hint">{{ group.hint }}</span>
        </div>
        <div class="perm-group-actions">
          <el-button link type="primary" size="small" :disabled="disabled" @click="setGroup(group, 'allow')">全部允许</el-button>
          <el-button link type="danger" size="small" :disabled="disabled" @click="setGroup(group, 'deny')">全部禁止</el-button>
          <el-button link size="small" :disabled="disabled" @click="setGroup(group, '')">恢复默认</el-button>
        </div>
      </div>
      <div class="perm-items">
        <div v-for="item in group.items" :key="item.key" class="perm-item">
          <span class="perm-label" :class="stateClass(item.key)">{{ item.label }}</span>
          <el-select
            :model-value="stateOf(item.key)"
            size="small"
            class="perm-select"
            :disabled="disabled"
            @change="(value) => setItem(item.key, value)"
          >
            <el-option label="继承" value="" />
            <el-option label="允许" value="allow" />
            <el-option label="禁止" value="deny" />
          </el-select>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.perm-picker { display: flex; flex-direction: column; gap: 12px; }
.perm-group {
  border: 1px solid var(--app-line);
  border-radius: 10px;
  overflow: hidden;
  background: #fff;
}
.perm-group-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  background: #f8faff;
  border-bottom: 1px solid var(--app-line-soft);
}
.perm-group-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; font-size: 13px; }
.perm-items {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
  gap: 6px 14px;
  padding: 10px 12px;
}
.perm-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 30px;
}
.perm-label { font-size: 12.5px; color: var(--app-ink-soft); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.perm-label.is-allow { color: #047857; font-weight: 650; }
.perm-label.is-deny { color: #be123c; font-weight: 650; text-decoration: line-through; }
.perm-select { width: 86px; flex: none; }
@media (max-width: 640px) {
  .perm-items { grid-template-columns: 1fr; padding: 8px 10px; }
}
</style>
