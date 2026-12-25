<script setup>
// Unified contract ownership + authorization scopes (department -> position -> user).
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api, session } from "../api";
import { usePermissions } from "../permissions";

const props = defineProps({
  departmentId: { type: [Number, String], default: "" },
  department: { type: String, default: "" },
  managers: { type: Array, default: () => [] },
  showManagers: { type: Boolean, default: true },
  departmentEditable: { type: Boolean, default: true },
  contractId: { type: [Number, String], default: "" },
});
const emit = defineEmits([
  "update:departmentId", "update:department", "update:managers",
]);

const { can } = usePermissions();
const canGrant = computed(() => can("contract:grant") && props.showManagers);
const assignableDepartments = computed(
  () => session.meta?.assignable_departments || []
);
const EMPTY_OPTIONS = {
  departments: [], positions: [], users: [],
  flag_ceiling: { view: true, edit: false, files: false, delete: false },
  assign_scope: {
    scope: "self", department_ids: [], can_grant_departments: false,
    can_grant_positions: false, allow_ungrouped_positions: false,
  },
};
const options = ref({ ...EMPTY_OPTIONS });
const treeData = ref([]);
const treeKeyword = ref("");
const treeRef = ref();
const selectedRows = ref([]);
const loading = ref(false);
let internalUpdate = false;

const departmentChoices = computed(() => {
  const source = (options.value.departments || []).length
    ? options.value.departments
    : assignableDepartments.value;
  return source.map((d) => ({ ...d, label: d.label || d.name }));
});

const SUBJECT_LABELS = { department: "部门", position: "职位", user: "人员" };
function subjectLabel(type) {
  return SUBJECT_LABELS[type] || type;
}

const scopeHint = computed(() => {
  const labels = {
    all: "全部部门", department_tree: "本部门及下级部门",
    department: "本部门", self: "仅本人",
  };
  const s = options.value.assign_scope || {};
  const parts = [`可授权范围：${labels[s.scope] || "本部门"}`];
  const ceil = options.value.flag_ceiling || {};
  const names = [];
  if (ceil.view) names.push("查看");
  if (ceil.edit) names.push("修改");
  if (ceil.files) names.push("管理文件");
  if (ceil.delete) names.push("删除");
  if (names.length) parts.push(`可授予：${names.join("/")}`);
  return parts.join(" · ");
});

const flagCeiling = computed(() => options.value.flag_ceiling || {});

function defaultFlags() {
  const ceil = flagCeiling.value;
  return {
    view: true,
    edit: Boolean(ceil.edit),
    files: Boolean(ceil.files),
    delete: false,
  };
}

function boolFlag(value) {
  return value === true || value === 1 || value === "1" || value === "true";
}

function normalizeOptions(data) {
  const base = data || {};
  return {
    departments: base.departments || [],
    positions: base.positions || [],
    users: base.users || [],
    flag_ceiling: {
      view: true,
      edit: Boolean(base.flag_ceiling?.edit),
      files: Boolean(base.flag_ceiling?.files),
      delete: Boolean(base.flag_ceiling?.delete),
    },
    assign_scope: {
      scope: base.assign_scope?.scope || "self",
      department_ids: base.assign_scope?.department_ids || [],
      can_grant_departments: Boolean(base.assign_scope?.can_grant_departments),
      can_grant_positions: Boolean(base.assign_scope?.can_grant_positions),
      allow_ungrouped_positions: Boolean(base.assign_scope?.allow_ungrouped_positions),
    },
  };
}

function buildTree(opts) {
  const depts = opts.departments || [];
  const users = opts.users || [];
  const positions = opts.positions || [];
  const deptMap = new Map(depts.map((d) => [d.id, d]));
  const childDepts = new Map();
  depts.forEach((d) => {
    const parentId = d.parent_id && deptMap.has(d.parent_id) ? d.parent_id : null;
    if (!childDepts.has(parentId)) childDepts.set(parentId, []);
    childDepts.get(parentId).push(d);
  });

  function userDeptId(user) {
    if (user.department_id) return user.department_id;
    const match = depts.find((d) => d.name === user.department);
    return match ? match.id : null;
  }

  function posApplies(pos, deptId) {
    const scope = pos.scope || (pos.department_id ? "department" : "shared");
    if (scope !== "department") return true;
    return (pos.applicable_department_ids || []).includes(deptId);
  }

  function userNode(user, deptId, posId, parentPath) {
    return {
      key: `u:${deptId || 0}:${posId || 0}:${user.id}`,
      label: user.display_name,
      path: `${parentPath} / ${user.display_name}`,
      node_type: "user",
      department_id: deptId || null,
      position_id: posId || null,
      user_id: user.id,
      children: [],
    };
  }

  function positionNode(pos, deptId, deptName) {
    const path = deptId
      ? `${deptName} / ${pos.name}`
      : `〔无部门职位〕${pos.name}`;
    const node = {
      key: `p:${deptId || 0}:${pos.id}`,
      label: pos.name,
      path,
      node_type: "position",
      department_id: deptId || null,
      position_id: pos.id,
      user_id: null,
      children: [],
    };
    if (deptId) {
      const holders = users.filter(
        (u) => u.position_id === pos.id && userDeptId(u) === deptId
      );
      node.children = holders.map((u) =>
        userNode(u, deptId, pos.id, path)
      );
    }
    return node;
  }

  function deptNode(dept) {
    const node = {
      key: `d:${dept.id}`,
      label: dept.name,
      path: dept.name,
      node_type: "department",
      department_id: dept.id,
      position_id: null,
      user_id: null,
      children: [],
    };
    const usedUsers = new Set();
    positions.filter((p) => posApplies(p, dept.id)).forEach((pos) => {
      const pnode = positionNode(pos, dept.id, dept.name);
      pnode.children.forEach((c) => usedUsers.add(c.user_id));
      node.children.push(pnode);
    });
    users
      .filter((u) => userDeptId(u) === dept.id && !usedUsers.has(u.id))
      .forEach((u) => node.children.push(userNode(u, dept.id, 0, dept.name)));
    return node;
  }

  function attachChildren(parentNode, deptId) {
    (childDepts.get(deptId) || []).forEach((child) => {
      const childNode = deptNode(child);
      parentNode.children.push(childNode);
      attachChildren(childNode, child.id);
    });
  }

  const roots = [];
  (childDepts.get(null) || []).forEach((dept) => {
    const rootNode = deptNode(dept);
    attachChildren(rootNode, dept.id);
    roots.push(rootNode);
  });
  if (opts.assign_scope?.allow_ungrouped_positions) {
    positions
      .filter((p) => (p.scope || (p.department_id ? "department" : "shared")) !== "department")
      .forEach((pos) => roots.push(positionNode(pos, 0, "")));
  }
  users
    .filter((u) => userDeptId(u) === null)
    .forEach((u) => roots.push(userNode(u, 0, u.position_id || 0, "〔未分配部门〕")));
  return roots;
}

const nodeMap = computed(() => {
  const map = new Map();
  function walk(nodes) {
    (nodes || []).forEach((node) => {
      map.set(node.key, node);
      walk(node.children);
    });
  }
  walk(treeData.value);
  return map;
});

function serializeRows() {
  return selectedRows.value.map((row) => {
    const item = {
      subject_type: row.node_type,
      permissions: {
        view: row.flags.view ? 1 : 0,
        edit: row.flags.edit ? 1 : 0,
        files: row.flags.files ? 1 : 0,
        delete: row.flags.delete ? 1 : 0,
      },
    };
    if (row.node_type === "department") {
      item.department_id = row.department_id;
    } else if (row.node_type === "position") {
      if (row.department_id !== null && row.department_id !== "") {
        item.department_id = row.department_id;
      }
      item.position_id = row.position_id;
    } else {
      item.user_id = row.user_id;
    }
    return item;
  });
}

function emitManagers() {
  internalUpdate = true;
  emit("update:managers", serializeRows());
  nextTick(() => { internalUpdate = false; });
}

function onTreeCheck() {
  const checked = treeRef.value?.getCheckedKeys() || [];
  const previous = new Map(selectedRows.value.map((row) => [row.key, row]));
  const next = [];
  checked.forEach((key) => {
    const node = nodeMap.value.get(key);
    if (!node) return;
    const exist = previous.get(key);
    if (exist) {
      next.push(exist);
    } else {
      next.push({
        key,
        path: node.path,
        node_type: node.node_type,
        department_id: node.department_id || null,
        position_id: node.position_id || null,
        user_id: node.user_id || null,
        flags: defaultFlags(),
      });
    }
  });
  selectedRows.value = next;
  emitManagers();
}

function removeRow(row) {
  selectedRows.value = selectedRows.value.filter((item) => item.key !== row.key);
  if (treeRef.value && nodeMap.value.has(row.key)) {
    treeRef.value.setChecked(row.key, false, false);
  }
  emitManagers();
}

function readItemFlag(item, permNames, itemNames, fallback) {
  const perms = item.permissions;
  if (perms && typeof perms === "object") {
    for (const name of permNames) {
      if (name in perms) return boolFlag(perms[name]);
    }
  }
  for (const name of itemNames) {
    if (name in item) return boolFlag(item[name]);
  }
  return fallback;
}

function rowFromItem(item, index) {
  const stype = (item.subject_type || item.target_type
    || (item.user_id ? "user" : item.position_id ? "position" : "department"));
  const defaults = defaultFlags();
  const flags = {
    view: readItemFlag(item, ["view"], ["view", "can_view"], defaults.view),
    edit: readItemFlag(item, ["edit"], ["edit", "can_edit"], defaults.edit),
    files: readItemFlag(item, ["files", "manage_files"], ["files", "can_manage_files"], defaults.files),
    delete: readItemFlag(item, ["delete"], ["delete", "can_delete"], defaults.delete),
  };
  let deptId = item.department_id ?? null;
  let posId = item.position_id ?? null;
  let userId = item.user_id ?? null;
  let key = `raw:${stype}:${index}`;
  if (stype === "department") {
    key = `d:${deptId}`;
  } else if (stype === "position") {
    key = `p:${deptId || 0}:${posId}`;
  } else {
    const found = [...nodeMap.value.values()].find(
      (node) => node.node_type === "user" && node.user_id === userId
    );
    key = found ? found.key : `u:0:${posId || 0}:${userId}`;
  }
  const node = nodeMap.value.get(key);
  if (node) {
    deptId = node.department_id;
    posId = node.position_id;
  }
  return {
    key,
    path: node ? node.path : (item.label || `${subjectLabel(stype)} #${userId || posId || deptId}`),
    node_type: stype,
    department_id: deptId,
    position_id: posId,
    user_id: userId,
    flags,
  };
}

function applyManagers(list) {
  const rows = Array.isArray(list) ? list : [];
  selectedRows.value = rows.map(rowFromItem);
  internalUpdate = true;
  nextTick(() => {
    const keys = selectedRows.value
      .map((row) => row.key)
      .filter((key) => nodeMap.value.has(key));
    treeRef.value?.setCheckedKeys(keys);
    nextTick(() => { internalUpdate = false; });
  });
}

function matchTree(node, keyword) {
  const text = `${node.path || ""} ${node.label || ""}`.toLowerCase();
  if (!keyword || text.includes(keyword)) return true;
  return (node.children || []).some((child) => matchTree(child, keyword));
}

function filterNode(value, data) {
  const keyword = String(value || "").trim().toLowerCase();
  return matchTree(data, keyword);
}

function filterTree(value) {
  treeRef.value?.filter(value);
}

function onDepartmentChange(id) {
  const dept = departmentChoices.value.find(
    (d) => String(d.id) === String(id)
  );
  emit("update:departmentId", id === "" || id === null ? "" : id);
  emit("update:department", dept ? dept.name : "");
}

watch(
  () => props.managers,
  (list) => {
    if (internalUpdate || !treeRef.value) return;
    applyManagers(list);
  },
  { immediate: true }
);

watch(treeKeyword, (value) => {
  nextTick(() => filterTree(value));
});

onMounted(async () => {
  if (props.departmentEditable && !props.departmentId && props.department) {
    const match = departmentChoices.value.find(
      (d) => d.name === props.department
    );
    if (match) emit("update:departmentId", match.id);
  }
  if (!canGrant.value) return;
  loading.value = true;
  try {
    const query = props.contractId
      ? `?contract_id=${encodeURIComponent(props.contractId)}`
      : "?intent=create";
    const response = await api.get(`/contracts/access-options${query}`);
    options.value = normalizeOptions(response.data);
    treeData.value = buildTree(options.value);
    await nextTick();
    applyManagers(props.managers);
    filterTree(treeKeyword.value);
  } catch (error) {
    ElMessage.error(error.message || "加载授权范围选项失败");
  } finally {
    loading.value = false;
  }
});
</script>

<template>
  <div class="ownership-block" v-loading="loading">
    <el-row v-if="departmentEditable" :gutter="16">
      <el-col :xs="24" :sm="12" :md="8">
        <el-form-item label="合同归属部门">
          <el-select
            :model-value="departmentId"
            filterable
            clearable
            placeholder="选择合同归属部门"
            style="width: 100%"
            @change="onDepartmentChange"
          >
            <el-option
              v-for="dept in departmentChoices"
              :key="dept.id"
              :label="dept.label"
              :value="dept.id"
            />
          </el-select>
          <div class="tool-hint">
            合同归属部门决定数据归属；可授权范围受你的权限范围限制。
          </div>
        </el-form-item>
      </el-col>
    </el-row>

    <div v-if="canGrant" class="manager-section">
      <div class="manager-head">
        <div class="manager-title">
          <strong>归属与授权范围</strong>
          <HintTip
            content="按 部门 → 职位 → 人员 三级树多选授权对象；每个勾选对象可单独设置查看 / 修改 / 管理文件 / 删除权限。勾选部门只授权该部门及下级成员，勾选职位授权该部门范围内该职位任职者，勾选人员仅授权该人员；同时命中多个条目时权限取并集。已选对象无需逐条再次添加。"
          />
          <span class="tool-hint">{{ scopeHint }}</span>
        </div>
      </div>
      <div class="scope-layout">
        <div class="scope-tree-panel">
          <el-input
            v-model="treeKeyword"
            size="small"
            clearable
            placeholder="搜索部门 / 职位 / 人员"
          />
          <el-tree
            ref="treeRef"
            class="scope-tree"
            :data="treeData"
            node-key="key"
            show-checkbox
            check-strictly
            default-expand-all
            :props="{ label: 'label', children: 'children' }"
            :filter-node-method="filterNode"
            empty-text="没有可授权的对象"
            @check="onTreeCheck"
          />
        </div>
        <div class="scope-selected-panel">
          <div v-if="!selectedRows.length" class="tool-hint">
            尚未选择授权对象，可在此提前指定授权范围，创建后立即生效。
          </div>
          <div v-for="row in selectedRows" :key="row.key" class="scope-row">
            <div class="scope-row-main">
              <el-tag size="small" effect="plain">{{ subjectLabel(row.node_type) }}</el-tag>
              <span class="scope-path">{{ row.path }}</span>
              <el-button link type="danger" size="small" @click="removeRow(row)">
                移除
              </el-button>
            </div>
            <el-checkbox-group class="scope-flags">
              <el-checkbox v-model="row.flags.view" size="small" @change="emitManagers">查看</el-checkbox>
              <el-checkbox
                v-model="row.flags.edit"
                size="small"
                :disabled="!flagCeiling.edit"
                @change="emitManagers"
              >修改</el-checkbox>
              <el-checkbox
                v-model="row.flags.files"
                size="small"
                :disabled="!flagCeiling.files"
                @change="emitManagers"
              >管理文件</el-checkbox>
              <el-checkbox
                v-model="row.flags.delete"
                size="small"
                :disabled="!flagCeiling.delete"
                @change="emitManagers"
              >删除</el-checkbox>
            </el-checkbox-group>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ownership-block { width: 100%; }
.manager-section {
  margin-top: 6px;
  padding: 12px 14px;
  border: 1px dashed var(--app-line);
  border-radius: 10px;
  background: var(--app-bg-soft, #f8faff);
}
.manager-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.manager-title {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
  font-size: 13px;
}
.scope-layout {
  display: grid;
  grid-template-columns: minmax(240px, 0.9fr) minmax(300px, 1.2fr);
  gap: 12px;
  margin-top: 10px;
  align-items: start;
}
.scope-tree-panel {
  border: 1px solid var(--app-line);
  border-radius: 8px;
  padding: 8px;
  background: var(--app-surface, #fff);
}
.scope-tree {
  max-height: 300px;
  overflow: auto;
  margin-top: 8px;
  font-size: 13px;
}
.scope-selected-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 70px;
}
.scope-row {
  padding: 8px 10px;
  border: 1px solid var(--app-line);
  border-radius: 8px;
  background: var(--app-surface, #fff);
}
.scope-row-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.scope-path {
  flex: 1 1 160px;
  font-size: 13px;
  color: var(--app-text);
  word-break: break-word;
}
.scope-flags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 6px;
}
@media (max-width: 900px) {
  .scope-layout { grid-template-columns: 1fr; }
}
</style>
