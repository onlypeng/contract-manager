<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, session } from "../api";
import { usePermissions } from "../permissions";
import { useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const rows = ref([]);
const { isBusy, run: runRow } = useRowBusy();
const departments = ref([]);
const positions = ref([]);
const genders = ref([]);
const roleOptions = ref([]);
const FALLBACK_ROLE_LABELS = {
  admin: "管理员",
  system_admin: "系统管理员",
  legal: "法务",
  business: "业务发起人",
  approver: "审批人",
  viewer: "只读",
};
const roleLabels = computed(() => {
  const map = { ...FALLBACK_ROLE_LABELS };
  roleOptions.value.forEach((item) => { map[item.value] = item.label; });
  return map;
});
function roleLabelList(row) {
  const codes = (row.roles && row.roles.length) ? row.roles : (row.role ? [row.role] : []);
  return codes.map((code) => roleLabels.value[code] || code);
}

const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);
const form = reactive({
  id: null,
  username: "",
  display_name: "",
  password: "",
  roles: ["business"],
  department_id: null,
  position_id: null,
  data_scope: "self",
  gender: "",
  email: "",
});
const SCOPE_RANK = { self: 0, department: 1, department_tree: 2, all: 3 };
const { can, isAdmin, dataScope } = usePermissions();
const callerKeys = computed(() => new Set(session.meta?.permissions?.keys || []));
const scopeOptions = computed(() => {
  const ownRank = SCOPE_RANK[dataScope.value] ?? 0;
  return (session.meta?.data_scope_options || []).map((opt) => ({
    ...opt,
    disabled: !isAdmin.value && (SCOPE_RANK[opt.value] ?? 0) > ownRank,
  }));
});
function scopeLabel(value) {
  return (session.meta?.data_scope_options || [])
    .find((item) => item.value === value)?.label || value || "仅本人";
}
function roleOptionDisabled(item) {
  if (!item.is_active) return true;
  if (isAdmin.value) return false;
  const keys = item.permissions || [];
  return keys.some((key) => !callerKeys.value.has(key));
}
function roleOptionLabel(item) {
  if (!item.is_active) return `${item.label}（已停用）`;
  if (roleOptionDisabled(item)) return `${item.label}（超出自身权限）`;
  return item.label;
}

// 职位归属类型：部门通用 / 独立于部门（任意部门可选）；部门独有仅所属
// 部门及其下级部门可选。未返回 scope 的历史数据按是否绑定部门推断。
function deptAncestorIds(deptId) {
  const ids = new Set();
  const guard = new Set();
  let current = deptId;
  while (current && !guard.has(current)) {
    ids.add(current);
    guard.add(current);
    const row = departments.value.find((d) => d.id === current);
    current = row ? row.parent_id : null;
  }
  return ids;
}

function positionScope(p) {
  return p.scope || (p.department_id ? "department" : "shared");
}

const filteredPositions = computed(() => {
  const chain = deptAncestorIds(form.department_id);
  return positions.value.filter((p) => {
    if (positionScope(p) !== "department") return true;
    return Boolean(p.department_id) && chain.has(p.department_id);
  });
});

function positionLabel(p) {
  const scope = positionScope(p);
  if (scope === "shared") return `${p.name}（通用）`;
  if (scope === "independent") return `${p.name}（独立）`;
  if (p.department_id === form.department_id) return p.name;
  const owner = departments.value.find((d) => d.id === p.department_id);
  return `${p.name}（${owner?.name || p.department_name || "上级部门"}）`;
}

function onDepartmentChange() {
  if (!form.position_id) return;
  const selected = positions.value.find((p) => p.id === form.position_id);
  if (!selected) return;
  const chain = deptAncestorIds(form.department_id);
  if (positionScope(selected) === "department"
      && selected.department_id && !chain.has(selected.department_id)) {
    form.position_id = null;
    ElMessage.info("所选职位不适用于当前部门，已自动清空，请重新选择职位。");
  }
}

const previewOpen = ref(false);
const previewLoading = ref(false);
const previewData = ref(null);
const previewFilter = ref("all");
const previewLabel = ref("");
const previewItems = computed(() => {
  const items = previewData.value?.items || [];
  if (previewFilter.value === "effective") return items.filter((item) => item.effective);
  if (previewFilter.value === "denied") return items.filter((item) => !item.effective);
  return items;
});
const previewGroups = computed(() => {
  const map = new Map();
  previewItems.value.forEach((item) => {
    if (!map.has(item.group)) {
      map.set(item.group, { key: item.group, label: item.group_label, items: [] });
    }
    map.get(item.group).items.push(item);
  });
  return [...map.values()];
});
const capabilityCeilingText = computed(() => {
  const ceil = previewData.value?.contract_capability_ceiling;
  if (!ceil) return "";
  const names = [
    ["view", "查看"], ["edit", "修改"], ["files", "管理文件"], ["delete", "删除"],
  ].filter(([key]) => ceil[key]).map(([, label]) => label);
  return names.join(" / ") || "无";
});

async function loadPreview(path, payload) {
  previewLoading.value = true;
  previewOpen.value = true;
  previewFilter.value = "all";
  previewData.value = null;
  try {
    const response = payload
      ? await api.post(path, payload)
      : await api.get(path);
    previewData.value = response.data;
  } catch (error) {
    ElMessage.error(error.message);
    previewOpen.value = false;
  } finally {
    previewLoading.value = false;
  }
}

function openUserPreview(row) {
  runRow(row, "preview", () => {
    previewLabel.value = `${row.display_name}（${row.username}）`;
    return loadPreview(`/admin/users/${row.id}/permissions`);
  });
}

function openFormPreview() {
  const dept = departments.value.find((d) => d.id === form.department_id)?.name || "未分配部门";
  const pos = positions.value.find((p) => p.id === form.position_id)?.name || "未分配职位";
  const roleText = form.roles.length
    ? form.roles.map((code) => roleLabels.value[code] || code).join(" / ")
    : "未选择角色";
  previewLabel.value = `${form.display_name || "当前编辑用户"} · ${roleText} · ${dept} / ${pos}`;
  loadPreview("/admin/permissions/preview", {
    roles: form.roles,
    department_id: form.department_id,
    position_id: form.position_id,
    data_scope: form.data_scope === "self" ? "" : form.data_scope,
  });
}

const meta = computed(() => session.meta || {});
const canManage = computed(() => can("user:manage"));

const resetOpen = ref(false);
const resetTarget = ref(null);
const resetPassword = ref("");

const currentUserId = computed(() => session.user?.id);

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/admin/users");
  if (isStale()) return;
  rows.value = response.data.items;
  roleOptions.value = response.data.roles || [];
  departments.value = response.data.departments;
  positions.value = response.data.positions || [];
  genders.value = response.data.genders;
});

function openCreate() {
  dialogMode.value = "create";
  const defaultRole = roleOptions.value.find((r) => r.value === "business" && r.is_active)
    ? "business"
    : ((roleOptions.value.find((r) => r.is_active) || {}).value || "");
  Object.assign(form, {
    id: null, username: "", display_name: "", password: "",
    roles: defaultRole ? [defaultRole] : [],
    department_id: null, position_id: null, data_scope: "self", gender: "",
    email: "",
  });
  dialogOpen.value = true;
}

function openEdit(row) {
  dialogMode.value = "edit";
  Object.assign(form, {
    id: row.id,
    username: row.username,
    display_name: row.display_name,
    password: "",
    roles: (row.roles && row.roles.length) ? [...row.roles] : (row.role ? [row.role] : []),
    department_id: row.department_id || null,
    position_id: row.position_id || null,
    data_scope: row.data_scope || "self",
    gender: row.gender || "",
    email: row.email || "",
  });
  dialogOpen.value = true;
}

async function save() {
  const fieldError = firstFieldError(form, {
    username: "用户名", display_name: "姓名", email: "邮箱", password: "密码",
  });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  busy.value = true;
  try {
    const payload = {
      username: form.username,
      display_name: form.display_name,
      password: form.password,
      roles: form.roles,
      role: form.roles[0] || "",
      department_id: form.department_id,
      position_id: form.position_id,
      data_scope: form.data_scope,
      gender: form.gender,
      email: form.email,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/admin/users", payload)
      : await api.put(`/admin/users/${form.id}`, payload);
    ElMessage.success(response.message);
    dialogOpen.value = false;
    refresh();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function toggle(row) {
  try {
    await ElMessageBox.confirm(
      row.is_active
        ? `停用后「${row.display_name}」将无法登录，历史数据保留。`
        : `启用后「${row.display_name}」可以重新登录系统。`,
      row.is_active ? "停用账号" : "启用账号",
      { confirmButtonText: row.is_active ? "停用" : "启用", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "toggle", async () => {
    try {
      const response = await api.post(`/admin/users/${row.id}/toggle`, {});
      row.is_active = response.data?.is_active ?? !row.is_active;
      ElMessage.success(response.message);
      refresh();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

const policyOpen = ref(false);
const policies = ref([]);
const policyLoading = ref(false);
const policyBusy = ref(false);
const policyForm = reactive({
  subject_type: "user",
  subject_id: null,
  scope_level: "self",
});
const assignableDepts = computed(() => session.meta?.assignable_departments || []);
const assignableDeptIds = computed(
  () => new Set(assignableDepts.value.map((d) => d.id))
);
const assignableDeptNames = computed(
  () => new Set(assignableDepts.value.map((d) => d.name))
);
const subjectOptions = computed(() => {
  if (policyForm.subject_type === "department") {
    const base = isAdmin.value ? departments.value : assignableDepts.value;
    return base.map((d) => ({ value: d.id, label: d.label || d.name }));
  }
  if (policyForm.subject_type === "position") {
    return positions.value
      .filter((p) => {
        if (isAdmin.value) return true;
        const scope = p.scope || (p.department_id ? "department" : "shared");
        if (scope === "department") return assignableDeptIds.value.has(p.department_id);
        return dataScope.value === "all";
      })
      .map((p) => ({
        value: p.id,
        label: p.department_name ? `${p.name}（${p.department_name}）` : p.name,
      }));
  }
  return rows.value
    .filter((u) => {
      if (isAdmin.value) return true;
      if (u.id === session.user?.id) return true;
      if (u.department_id) return assignableDeptIds.value.has(u.department_id);
      return assignableDeptNames.value.has((u.department || "").trim());
    })
    .map((u) => ({
      value: u.id,
      label: `${u.display_name}（${u.username}）`,
    }));
});

async function loadPolicies() {
  policyLoading.value = true;
  try {
    const response = await api.get("/admin/scope-policies");
    policies.value = response.data.items || [];
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    policyLoading.value = false;
  }
}

function openPolicies() {
  policyForm.subject_type = "user";
  policyForm.subject_id = null;
  policyForm.scope_level = "self";
  policyOpen.value = true;
  loadPolicies();
}

function editPolicy(item) {
  policyForm.subject_type = item.subject_type;
  policyForm.subject_id = item.subject_id;
  policyForm.scope_level = item.scope_level;
}

async function savePolicy() {
  if (!policyForm.subject_id) {
    ElMessage.warning("请选择要配置的对象");
    return;
  }
  policyBusy.value = true;
  try {
    const response = await api.put("/admin/scope-policies", {
      subject_type: policyForm.subject_type,
      subject_id: policyForm.subject_id,
      scope_level: policyForm.scope_level,
    });
    ElMessage.success(response.message);
    policyForm.subject_id = null;
    policyForm.scope_level = "self";
    await loadPolicies();
    refresh();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    policyBusy.value = false;
  }
}

async function clearPolicy(item) {
  try {
    await ElMessageBox.confirm(
      `将「${item.target_name || item.subject_id}」的数据范围策略恢复为默认“仅本人”？`,
      "移除数据范围策略",
      { confirmButtonText: "移除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  try {
    const response = await api.put("/admin/scope-policies", {
      subject_type: item.subject_type,
      subject_id: item.subject_id,
      scope_level: "self",
    });
    ElMessage.success(response.message);
    await loadPolicies();
    refresh();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function openReset(row) {
  resetTarget.value = row;
  resetPassword.value = "";
  resetOpen.value = true;
}

async function confirmReset() {
  if (resetPassword.value.length < 6) {
    ElMessage.warning("新密码至少 6 位");
    return;
  }
  busy.value = true;
  try {
    const response = await api.post(`/admin/users/${resetTarget.value.id}/reset-password`, {
      new_password: resetPassword.value,
    });
    ElMessage.success(response.message);
    resetOpen.value = false;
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
        <div class="page-heading-title">用户管理</div>
        <div class="page-heading-sub">维护账号、角色、部门、职位与数据范围；功能权限只来自角色包</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManage" @click="openPolicies"><el-icon><Setting /></el-icon>数据范围策略</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate"><el-icon><Plus /></el-icon>新建用户</el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><UserFilled /></el-icon>用户列表</span>
        <span class="tool-hint">共 {{ rows.length }} 个账号</span>
      </div>
      <DataTable :loading="loading" :data="rows" empty-text="暂无用户">
        <el-table-column prop="username" label="用户名" width="130">
          <template #default="{ row }"><span class="mono">{{ row.username }}</span></template>
        </el-table-column>
        <el-table-column prop="display_name" label="姓名" width="120">
          <template #default="{ row }"><strong>{{ row.display_name }}</strong></template>
        </el-table-column>
        <el-table-column label="角色权限包" width="190">
          <template #default="{ row }">
            <el-tag
              v-for="label in roleLabelList(row)"
              :key="label"
              size="small"
              effect="plain"
              style="margin: 0 4px 4px 0"
            >{{ label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="部门" width="120">
          <template #default="{ row }">{{ row.dept_name || row.department || "-" }}</template>
        </el-table-column>
        <el-table-column label="职位" width="150">
          <template #default="{ row }">
            <span>{{ row.position_name || "-" }}</span>
          </template>
        </el-table-column>
        <el-table-column label="数据范围" width="180">
          <template #default="{ row }">
            <el-tag size="small" type="success" effect="plain">
              {{ scopeLabel(row.effective_data_scope || row.data_scope) }}
            </el-tag>
            <div v-if="row.data_scope_source && (row.effective_data_scope || row.data_scope) !== 'self'" class="tool-hint">
              {{ row.data_scope_source }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="性别" width="80">
          <template #default="{ row }">
            {{ genders.find((g) => g.value === row.gender)?.label || "-" }}
          </template>
        </el-table-column>
        <el-table-column label="邮箱" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">{{ row.email || "-" }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="230" align="right">
          <template #default="{ row }">
            <el-button link type="primary" :loading="isBusy(row, 'preview')" @click="openUserPreview(row)">权限</el-button>
            <template v-if="canManage">
              <el-button link type="primary" :disabled="isBusy(row)" @click="openEdit(row)">编辑</el-button>
              <el-button link :disabled="isBusy(row)" @click="openReset(row)">重置密码</el-button>
              <el-button
                link
                :type="row.is_active ? 'danger' : 'success'"
                :loading="isBusy(row, 'toggle')"
                :disabled="row.id === currentUserId || isBusy(row, 'toggle')"
                @click="toggle(row)"
              >{{ row.is_active ? "停用" : "启用" }}</el-button>
            </template>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog v-model="dialogOpen" :title="dialogMode === 'create' ? '新建用户' : '编辑用户'" width="680px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="用户名" :required="dialogMode === 'create'">
              <el-input v-model="form.username" :disabled="dialogMode === 'edit'" placeholder="登录账号" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="姓名" required>
              <el-input v-model="form.display_name" placeholder="真实姓名" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="dialogMode === 'create' ? '初始密码' : '重置密码（留空不改）'">
              <el-input v-model="form.password" type="password" show-password placeholder="至少 6 位" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="角色权限包（可多选）" required>
              <el-select v-model="form.roles" multiple collapse-tags style="width: 100%" placeholder="选择角色">
                <el-option
                  v-for="item in roleOptions"
                  :key="item.value"
                  :label="roleOptionLabel(item)"
                  :value="item.value"
                  :disabled="roleOptionDisabled(item)"
                >
                  <div class="role-option-row">
                    <span>{{ item.label }}</span>
                    <span class="tool-hint">{{ item.permission_count || 0 }} 项权限</span>
                  </div>
                </el-option>
              </el-select>
              <div class="tool-hint">可同时挂多个角色，功能权限取并集；角色只决定“能做什么”，不携带数据范围。</div>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="部门">
              <el-select v-model="form.department_id" clearable placeholder="未分配" style="width: 100%" @change="onDepartmentChange">
                <el-option v-for="d in departments" :key="d.id" :label="d.label || d.name" :value="d.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="职位">
              <el-select v-model="form.position_id" clearable filterable placeholder="未分配" style="width: 100%">
                <el-option
                  v-for="p in filteredPositions"
                  :key="p.id"
                  :label="positionLabel(p)"
                  :value="p.id"
                />
              </el-select>
              <div class="tool-hint">可选本部门 / 上级部门独有职位 + 部门通用 / 独立于部门职位；职位影响组织归属与数据范围 <HintTip content="部门独有职位适用于其所属部门及下级部门；部门通用职位所有部门可担任；独立于部门职位（如系统管理员）不归属部门体系，任意部门用户可担任。职位不再配置功能权限。" /></div>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="数据范围（用户例外）">
              <el-select v-model="form.data_scope" style="width: 100%">
                <el-option
                  v-for="opt in scopeOptions"
                  :key="opt.value"
                  :label="opt.label"
                  :value="opt.value"
                  :disabled="opt.disabled"
                />
              </el-select>
              <div class="tool-hint">
                不选或“仅本人”表示不单独覆盖；部门/职位策略命中时取最高。当前账号可设置的最高范围为「{{ scopeLabel(dataScope) }}」<template v-if="!isAdmin">，更高选项仅管理员可选</template>。
              </div>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="性别">
              <el-select v-model="form.gender" clearable placeholder="未填写" style="width: 100%">
                <el-option v-for="g in genders" :key="g.value" :label="g.label" :value="g.value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="邮箱（审批完成通知用）">
              <el-input v-model="form.email" placeholder="例如：name@example.com；启用 SMTP 后可接收通知邮件" />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <div class="tool-hint">个人权限规则与禁止项已取消；如需临时例外请调整角色、数据范围或到合同详情页做合同级授权。</div>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="openFormPreview">预览最终权限</el-button>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="previewOpen" :title="`权限预览 · ${previewLabel}`" width="780px">
      <div v-loading="previewLoading">
        <template v-if="previewData">
          <div class="perm-preview-head">
            <div class="perm-preview-summary">
              <el-tag v-if="previewData.roles?.length" type="info" effect="plain">
                角色：{{ previewData.roles.map((code) => roleLabels[code] || code).join(" / ") }}
              </el-tag>
              <el-tag type="success" effect="plain">已授权 {{ previewData.effective_count }} / {{ previewData.total }}</el-tag>
              <el-tag type="info" effect="plain">未授权 {{ previewData.total - previewData.effective_count }}</el-tag>
              <el-tag type="info" effect="plain">数据范围：{{ previewData.data_scope_label || previewData.data_scope }}</el-tag>
              <el-tag v-if="capabilityCeilingText" type="warning" effect="plain">
                合同可授上限：{{ capabilityCeilingText }}
              </el-tag>
              <span class="tool-hint">生效链路：角色权限包（并集） + 数据范围策略（角色不携带数据范围）</span>
              <span v-if="previewData.contract_capability_note" class="tool-hint">
                {{ previewData.contract_capability_note }}
              </span>
              <span v-if="previewData.department_path?.length" class="tool-hint">
                部门链路：{{ previewData.department_path.join(" → ") }}
              </span>
            </div>
            <el-radio-group v-model="previewFilter" size="small">
              <el-radio-button value="all">全部</el-radio-button>
              <el-radio-button value="effective">已授权</el-radio-button>
              <el-radio-button value="denied">未授权</el-radio-button>
            </el-radio-group>
          </div>
          <div v-for="group in previewGroups" :key="group.key" class="perm-preview-group">
            <div class="perm-preview-group-title">{{ group.label }}</div>
            <div class="perm-preview-items">
              <div
                v-for="item in group.items"
                :key="item.key"
                class="perm-preview-item"
                :class="item.effective ? 'is-on' : 'is-off'"
              >
                <span class="perm-preview-label">{{ item.label }}</span>
                <span class="perm-preview-source">{{ item.effective ? "允许" : "未授权" }} · {{ item.source }}</span>
              </div>
            </div>
          </div>
        </template>
      </div>
      <template #footer>
        <el-button @click="previewOpen = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="policyOpen" title="数据范围策略" width="760px">
      <div class="tool-hint" style="margin-bottom: 10px">
        数据范围决定用户可见的合同范围：默认“仅本人经办、审批及被授权合同”；部门策略沿组织树向成员生效，职位策略对任职者生效，用户策略可覆盖个人；命中多条时取最高。
      </div>
      <el-form label-position="top" inline>
        <el-form-item label="对象类型">
          <el-select v-model="policyForm.subject_type" style="width: 120px" @change="policyForm.subject_id = null">
            <el-option label="用户" value="user" />
            <el-option label="部门" value="department" />
            <el-option label="职位" value="position" />
          </el-select>
        </el-form-item>
        <el-form-item label="对象">
          <el-select v-model="policyForm.subject_id" filterable clearable placeholder="选择对象" style="width: 220px">
            <el-option
              v-for="item in subjectOptions"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="数据范围">
          <el-select v-model="policyForm.scope_level" style="width: 210px">
            <el-option
              v-for="opt in scopeOptions"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
              :disabled="opt.disabled"
            />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="policyBusy" @click="savePolicy">设为该范围</el-button>
        </el-form-item>
      </el-form>
      <el-table v-loading="policyLoading" :data="policies" size="small" empty-text="暂无已配置的数据范围策略（全部用户默认仅本人）">
        <el-table-column prop="subject_label" label="对象类型" width="90" />
        <el-table-column prop="target_name" label="对象" min-width="150" />
        <el-table-column label="数据范围" width="180">
          <template #default="{ row }">
            <el-tag size="small" type="success" effect="plain">{{ scopeLabel(row.scope_level) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="140" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="editPolicy(row)">编辑</el-button>
            <el-button link type="danger" @click="clearPolicy(row)">移除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="policyOpen = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="resetOpen" title="重置密码" width="420px">
      <p class="tool-hint" style="margin-top: 0">为「{{ resetTarget?.display_name }}」设置新密码</p>
      <el-input v-model="resetPassword" type="password" show-password placeholder="至少 6 位" />
      <template #footer>
        <el-button @click="resetOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="confirmReset">确认重置</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.perm-collapse-title { display: inline-flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; }
.perm-preview-head { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.perm-preview-summary { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.perm-preview-group { margin-bottom: 12px; }
.perm-preview-group-title { font-size: 12.5px; font-weight: 700; color: var(--app-ink-soft); margin-bottom: 6px; }
.perm-preview-items { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 6px; }
.perm-preview-item { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 10px; border-radius: 8px; border: 1px solid var(--app-line); font-size: 12.5px; }
.perm-preview-item.is-on { background: #f0fdf4; border-color: #bbf7d0; }
.perm-preview-item.is-off { background: #f8fafc; color: var(--app-muted); }
.perm-preview-label { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.perm-preview-source { flex: none; font-size: 11px; color: var(--app-muted); }
.perm-preview-item.is-on .perm-preview-source { color: #047857; }
.role-option-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
</style>
