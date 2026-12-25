<script setup>
import { computed, ref } from "vue";
import { session } from "../api";

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  disabled: { type: Boolean, default: false },
});
const emit = defineEmits(["update:modelValue"]);

const keyword = ref("");
const allGroups = computed(() => session.meta?.permission_catalog || []);
const impliesMap = computed(() => session.meta?.permission_implies || {});
const callerKeys = computed(
  () => new Set(session.meta?.permissions?.keys || [])
);
const labelByKey = computed(() => {
  const map = {};
  allGroups.value.forEach((group) => {
    group.items.forEach((item) => { map[item.key] = item.label; });
  });
  return map;
});
const orderedKeys = computed(() =>
  allGroups.value.flatMap((group) => group.items.map((item) => item.key))
);

function expandKeys(keys) {
  const result = new Set(keys);
  const stack = [...result];
  while (stack.length) {
    const key = stack.pop();
    (impliesMap.value[key] || []).forEach((target) => {
      if (!result.has(target)) {
        result.add(target);
        stack.push(target);
      }
    });
  }
  return result;
}

const selected = computed(() => {
  const set = new Set(props.modelValue || []);
  const allowed = new Set(orderedKeys.value);
  return new Set([...set].filter((key) => allowed.has(key)));
});

function canPick(key) {
  return !props.disabled && callerKeys.value.has(key);
}

const lockedBy = computed(() => {
  const map = {};
  selected.value.forEach((key) => {
    expandKeys([key]).forEach((target) => {
      if (target === key) return;
      if (!map[target]) map[target] = [];
      if (!map[target].includes(key)) map[target].push(key);
    });
  });
  return map;
});

function emitSelection(nextSet) {
  const ordered = orderedKeys.value.filter((key) => nextSet.has(key));
  emit("update:modelValue", ordered);
}

function toggleItem(key, checked) {
  if (!canPick(key)) return;
  if (!checked && (lockedBy.value[key] || []).length) return;
  const next = new Set(selected.value);
  if (checked) {
    expandKeys([key]).forEach((item) => next.add(item));
  } else {
    next.delete(key);
  }
  emitSelection(next);
}

function selectableKeys(group) {
  return group.items
    .map((item) => item.key)
    .filter((key) => callerKeys.value.has(key));
}

function groupState(group) {
  const keys = selectableKeys(group);
  const chosen = keys.filter((key) => selected.value.has(key));
  return {
    total: keys.length,
    chosen: chosen.length,
    all: keys.length > 0 && chosen.length === keys.length,
    some: chosen.length > 0 && chosen.length < keys.length,
    locked: keys.length === 0 || props.disabled,
  };
}

function toggleGroup(group, checked) {
  if (props.disabled) return;
  const keys = selectableKeys(group);
  const next = new Set(selected.value);
  if (checked) {
    expandKeys(keys).forEach((key) => {
      if (callerKeys.value.has(key)) next.add(key);
    });
  } else {
    const groupKeySet = new Set(group.items.map((item) => item.key));
    const outside = [...selected.value].filter((key) => !groupKeySet.has(key));
    const keep = expandKeys(outside);
    groupKeySet.forEach((key) => {
      if (!keep.has(key)) next.delete(key);
    });
  }
  emitSelection(next);
}

function clearAll() {
  if (props.disabled) return;
  emitSelection(new Set());
}

const keywordTerm = computed(() => keyword.value.trim().toLowerCase());
const groups = computed(() => {
  const term = keywordTerm.value;
  return allGroups.value
    .map((group) => ({
      ...group,
      items: group.items.filter((item) => {
        if (!term) return true;
        return item.label.toLowerCase().includes(term)
          || item.key.toLowerCase().includes(term);
      }),
    }))
    .filter((group) => group.items.length);
});

const selectedCount = computed(() => selected.value.size);
const totalKeys = computed(() => orderedKeys.value.length);

function itemMeta(key) {
  const by = lockedBy.value[key] || [];
  return {
    available: callerKeys.value.has(key),
    locked: by.length > 0,
    lockedLabels: by.map((source) => labelByKey.value[source] || source),
  };
}
</script>

<template>
  <div class="perm-picker">
    <div class="perm-toolbar">
      <el-input
        v-model="keyword"
        size="small"
        clearable
        placeholder="搜索权限名称或标识"
        style="flex: 1 1 220px"
      />
      <span class="tool-hint">
        已授权 {{ selectedCount }} / {{ totalKeys }} 项；写/管理权限自动包含对应读权限
      </span>
      <el-button
        v-if="selectedCount"
        link
        size="small"
        :disabled="disabled"
        @click="clearAll"
      >清空全部</el-button>
    </div>
    <div v-if="!groups.length" class="tool-hint">没有匹配的权限项。</div>
    <div v-for="group in groups" :key="group.key" class="perm-group">
      <div class="perm-group-head">
        <div class="perm-group-title">
          <el-checkbox
            :model-value="groupState(group).all"
            :indeterminate="groupState(group).some"
            :disabled="groupState(group).locked"
            @change="(value) => toggleGroup(group, value)"
          >
            <strong>{{ group.label }}</strong>
          </el-checkbox>
          <span class="tool-hint">{{ group.hint }}</span>
        </div>
        <span class="perm-group-count">
          {{ groupState(group).chosen }} / {{ groupState(group).total }}
        </span>
      </div>
      <div class="perm-items">
        <div
          v-for="item in group.items"
          :key="item.key"
          class="perm-item"
          :class="{
            'is-on': selected.has(item.key),
            'is-locked': itemMeta(item.key).locked,
            'is-unavailable': !itemMeta(item.key).available,
          }"
        >
          <el-checkbox
            :model-value="selected.has(item.key)"
            :disabled="!canPick(item.key) || itemMeta(item.key).locked"
            @change="(value) => toggleItem(item.key, value)"
          >
            <span class="perm-label">{{ item.label }}</span>
          </el-checkbox>
          <span class="perm-key">{{ item.key }}</span>
          <span
            v-if="itemMeta(item.key).locked"
            class="perm-badge is-auto"
            :title="`由「${itemMeta(item.key).lockedLabels.join('、')}」自动包含`"
          >自动包含</span>
          <span
            v-else-if="!itemMeta(item.key).available"
            class="perm-badge is-scope"
            title="该权限超出你当前拥有的权限范围，无法授予"
          >超出自身权限</span>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.perm-picker { display: flex; flex-direction: column; gap: 12px; }
.perm-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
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
.perm-group-title {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  font-size: 13px;
}
.perm-group-count {
  font-size: 12px;
  color: var(--app-muted);
  font-variant-numeric: tabular-nums;
}
.perm-items {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 6px 14px;
  padding: 10px 12px;
}
.perm-item {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 2px 8px;
  border-radius: 8px;
  border: 1px solid transparent;
}
.perm-item.is-on { background: #f0fdf4; border-color: #bbf7d0; }
.perm-item.is-locked { background: #f8fafc; }
.perm-item.is-unavailable { opacity: 0.62; }
.perm-label { font-size: 12.5px; color: var(--app-ink-soft); }
.perm-item.is-on .perm-label { color: #047857; font-weight: 650; }
.perm-key {
  flex: 1;
  min-width: 0;
  font-size: 11px;
  color: var(--app-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  text-align: right;
}
.perm-badge {
  flex: none;
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 999px;
  border: 1px solid var(--app-line);
  color: var(--app-muted);
  background: #fff;
}
.perm-badge.is-auto { color: #0369a1; border-color: #bae6fd; background: #f0f9ff; }
.perm-badge.is-scope { color: #b45309; border-color: #fde68a; background: #fffbeb; }
@media (max-width: 640px) {
  .perm-items { grid-template-columns: 1fr; padding: 8px 10px; }
}
</style>
