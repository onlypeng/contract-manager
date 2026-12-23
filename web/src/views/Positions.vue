<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, session } from "../api";
import { usePermissions } from "../permissions";
import PermissionPicker from "../components/PermissionPicker.vue";
import { useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const route = useRoute();
const rows = ref([]);
const { isBusy, run: runRow } = useRowBusy();
const tableRef = ref(null);
const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);

const form = reactive({
  id: null,
  name: "",
  code: "",
  scope: "shared",
  department_id: null,
  description: "",
  is_active: true,
  sort_order: 0,
  permissions: [],
});

const SCOPE_LABELS = {
  shared: "部门通用",
  department: "部门独有",
  independent: "独立于部门",
};
function scopeOf(row) {
  return row.scope || (row.department_id ? "department" : "shared");
}
function onScopeChange() {
  if (form.scope !== "department") form.department_id = null;
}

const { can } = usePermissions();
const canManage = computed(() => can("position_manage"));
const departments = computed(() => session.meta?.departments || []);
const catalog = computed(() => session.meta?.permission_catalog || []);

// Department filter (also accepts ?department_id=<id> from the department page).
const filterDepartment = ref(route.query.department_id ? String(route.query.department_id) : "all");
const filteredRows = computed(() => {
  if (filterDepartment.value === "all") return rows.value;
  if (filterDepartment.value === "general") {
    return rows.value.filter((row) => scopeOf(row) === "shared");
  }
  if (filterDepartment.value === "independent") {
    return rows.value.filter((row) => scopeOf(row) === "independent");
  }
  const deptId = Number(filterDepartment.value);
  return rows.value.filter((row) => scopeOf(row) === "department" && row.department_id === deptId);
});

watch(filterDepartment, () => tableRef.value?.resetPage());

const rulesOpen = ref(false);
const rulesRow = ref(null);
const rulesGroups = computed(() => {
  const rules = rulesRow.value?.permissions || [];
  const allowSet = new Set(rules.filter((item) => !item.startsWith("!")));
  const denySet = new Set(rules.filter((item) => item.startsWith("!")).map((item) => item.slice(1)));
  return catalog.value
    .map((group) => ({
      key: group.key,
      label: group.label,
      items: group.items.filter((item) => allowSet.has(item.key) || denySet.has(item.key))
        .map((item) => ({
          ...item,
          state: allowSet.has(item.key) ? "allow" : "deny",
        })),
    }))
    .filter((group) => group.items.length);
});
const rulesEmpty = computed(() => !rulesRow.value?.permissions?.length);

function openRules(row) {
  rulesRow.value = row;
  rulesOpen.value = true;
}

function permissionSummary(rules) {
  const list = rules || [];
  const allow = list.filter((item) => !item.startsWith("!")).length;
  const deny = list.filter((item) => item.startsWith("!")).length;
  return { allow, deny };
}

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/positions");
  if (isStale()) return;
  rows.value = response.data.items;
});

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    id: null, name: "", code: "", scope: "shared", department_id: null,
    description: "", is_active: true, sort_order: 0, permissions: [],
  });
  dialogOpen.value = true;
}

function openEdit(row) {
  dialogMode.value = "edit";
  Object.assign(form, {
    id: row.id,
    name: row.name,
    code: row.code || "",
    scope: scopeOf(row),
    department_id: row.department_id || null,
    description: row.description || "",
    is_active: Boolean(row.is_active),
    sort_order: row.sort_order || 0,
    permissions: [...(row.permissions || [])],
  });
  dialogOpen.value = true;
}

async function save() {
  const fieldError = firstFieldError(form, { name: "职位名称", code: "职位编码" }, { name: 50 });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!form.name.trim()) {
    ElMessage.warning("请填写职位名称");
    return;
  }
  if (form.scope === "department" && !form.department_id) {
    ElMessage.warning("部门独有职位请选择所属部门");
    return;
  }
  busy.value = true;
  try {
    const payload = {
      name: form.name.trim(),
      code: form.code.trim(),
      scope: form.scope,
      department_id: form.scope === "department" ? form.department_id : null,
      description: form.description,
      is_active: form.is_active,
      sort_order: Number(form.sort_order) || 0,
      permissions: form.permissions,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/positions", payload)
      : await api.put(`/positions/${form.id}`, payload);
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
  await runRow(row, "toggle", async () => {
    try {
      const response = await api.post(`/positions/${row.id}/toggle`, {});
      row.is_active = response.data?.is_active ?? !row.is_active;
      ElMessage.success(response.message || "职位状态已更新。");
      refresh();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `删除职位「${row.name}」？职位上的权限规则将一并移除。`,
      "删除职位",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "remove", async () => {
    try {
      const response = await api.del(`/positions/${row.id}`);
      ElMessage.success(response.message);
      rows.value = rows.value.filter((item) => item.id !== row.id);
      refresh();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}
</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>新建职位
        </el-button>
      </div>
    </div>

    <div class="inline-note">职位配置说明 <HintTip content="职位分三种归属：部门通用（所有部门都可担任）、部门独有（仅所属部门及其下级部门可担任）、独立于部门（不归属部门体系，任意部门用户可担任，如系统管理员）。合同管理与合同权限均可按用户 / 部门 / 职位授权；职位规则覆盖部门规则，规则支持「允许」与「禁止」。数据范围与功能权限分离：部门通用/部门独有职位受所在部门数据范围掣肘，其规则不能突破部门数据范围上限；如需跨部门查看全部合同，请将「数据范围 → 查看全部部门合同」授予对应部门（如法律部/法务部）或使用独立于部门的职位，也可在用户个人权限特例中授予。" /></div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Postcard /></el-icon>职位列表</span>
        <div class="pos-toolbar">
          <el-select v-model="filterDepartment" size="small" style="width: 170px">
            <el-option label="全部职位" value="all" />
            <el-option label="部门通用" value="general" />
            <el-option label="独立于部门" value="independent" />
            <el-option v-for="d in departments" :key="d.id" :label="d.label || d.name" :value="String(d.id)" />
          </el-select>
          <span class="tool-hint">共 {{ filteredRows.length }} / {{ rows.length }} 个职位</span>
        </div>
      </div>
      <DataTable ref="tableRef" :data="filteredRows" :loading="loading" empty-text="暂无职位">
        <el-table-column prop="name" label="职位名称" min-width="160">
          <template #default="{ row }"><strong>{{ row.name }}</strong></template>
        </el-table-column>
        <el-table-column label="职位编码" width="130">
          <template #default="{ row }"><span class="mono">{{ row.code || "-" }}</span></template>
        </el-table-column>
        <el-table-column label="归属类型" width="120">
          <template #default="{ row }">
            <el-tag v-if="scopeOf(row) === 'shared'" size="small" type="info" effect="plain">部门通用</el-tag>
            <el-tag v-else-if="scopeOf(row) === 'independent'" size="small" type="warning" effect="plain">独立于部门</el-tag>
            <el-tag v-else size="small" type="primary" effect="plain">部门独有</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="所属部门" width="170">
          <template #default="{ row }">
            <template v-if="scopeOf(row) === 'department'">
              <span>{{ row.department_name || "-" }}</span>
              <el-tag size="small" type="info" effect="plain" style="margin-left: 6px">含下级</el-tag>
            </template>
            <span v-else class="tool-hint">{{ scopeOf(row) === 'shared' ? "全部部门可用" : "不归属部门" }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="说明" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">{{ row.description || "-" }}</template>
        </el-table-column>
        <el-table-column label="权限规则" width="190">
          <template #default="{ row }">
            <el-tag v-if="permissionSummary(row.permissions).allow" size="small" type="success" effect="plain">
              允许 {{ permissionSummary(row.permissions).allow }}
            </el-tag>
            <el-tag v-if="permissionSummary(row.permissions).deny" size="small" type="danger" effect="plain" style="margin-left: 6px">
              禁止 {{ permissionSummary(row.permissions).deny }}
            </el-tag>
            <el-button v-if="row.permissions?.length" link type="primary" size="small" style="margin-left: 6px" @click="openRules(row)">明细</el-button>
            <span v-if="!row.permissions?.length" class="tool-hint">继承默认</span>
          </template>
        </el-table-column>
        <el-table-column prop="user_count" label="用户数" width="86" align="right" />
        <el-table-column label="状态" width="86">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column v-if="canManage" label="操作" width="180" align="right">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="isBusy(row)" @click="openEdit(row)">编辑</el-button>
            <el-button link :loading="isBusy(row, 'toggle')" :disabled="isBusy(row, 'toggle') || isBusy(row, 'remove')" @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
            <el-button link type="danger" :loading="isBusy(row, 'remove')" :disabled="isBusy(row, 'toggle') || isBusy(row, 'remove')" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog v-model="dialogOpen" :title="dialogMode === 'create' ? '新建职位' : '编辑职位'" width="760px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="职位名称" required>
              <el-input v-model="form.name" placeholder="例如：合同专员" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="职位编码">
              <el-input v-model="form.code" placeholder="选填，例如：CONTRACT_SPECIALIST" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="归属类型">
              <el-radio-group v-model="form.scope" @change="onScopeChange">
                <el-radio value="shared">部门通用</el-radio>
                <el-radio value="department">部门独有</el-radio>
                <el-radio value="independent">独立于部门</el-radio>
              </el-radio-group>
              <div class="tool-hint">{{ {
                shared: "所有部门通用，任意部门用户都可担任该职位。",
                department: "仅所属部门及其下级部门可担任该职位。",
                independent: "不归属任何部门体系（如系统管理员），任意部门用户可担任。",
              }[form.scope] }}</div>
            </el-form-item>
          </el-col>
          <el-col v-if="form.scope === 'department'" :xs="24" :sm="12">
            <el-form-item label="所属部门" required>
              <el-select v-model="form.department_id" clearable filterable placeholder="选择部门独有职位的所属部门" style="width: 100%">
                <el-option v-for="d in departments" :key="d.id" :label="d.label || d.name" :value="d.id" />
              </el-select>
              <div class="tool-hint">适用于该部门及其下级部门的用户 <HintTip content="部门独有职位仅所属部门及其下级部门用户可担任；部门通用与独立于部门的职位不绑定部门，任意部门用户均可担任。" /></div>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="排序">
              <el-input-number v-model="form.sort_order" :min="0" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="状态">
              <el-switch v-model="form.is_active" active-text="启用" inactive-text="停用" />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="说明">
              <el-input v-model="form.description" placeholder="选填" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="权限规则（继承 / 允许 / 禁止）">
          <PermissionPicker v-model="form.permissions" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="rulesOpen" :title="`权限规则明细 · ${rulesRow?.name || ''}`" width="640px">
      <div v-if="rulesEmpty" class="empty-state">该职位未配置特殊规则，全部继承角色与部门。</div>
      <template v-else>
        <el-alert type="info" :closable="false" show-icon title="「允许」授予权限，「禁止」收回权限；职位规则优先于角色与部门规则。" style="margin-bottom: 12px" />
        <div v-for="group in rulesGroups" :key="group.key" class="rule-group">
          <div class="rule-group-title">{{ group.label }}</div>
          <div class="rule-items">
            <el-tag
              v-for="item in group.items"
              :key="item.key"
              :type="item.state === 'allow' ? 'success' : 'danger'"
              effect="plain"
              size="small"
            >
              {{ item.state === "allow" ? "允许" : "禁止" }} · {{ item.label }}
            </el-tag>
          </div>
        </div>
      </template>
      <template #footer>
        <el-button @click="rulesOpen = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.pos-toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.rule-group { margin-bottom: 12px; }
.rule-group-title { font-size: 12.5px; font-weight: 700; color: var(--app-ink-soft); margin-bottom: 6px; }
.rule-items { display: flex; flex-wrap: wrap; gap: 6px; }
</style>
