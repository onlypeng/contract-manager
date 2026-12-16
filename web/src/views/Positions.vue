<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, session } from "../api";
import PermissionPicker from "../components/PermissionPicker.vue";

const route = useRoute();
const loading = ref(false);
const rows = ref([]);
const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);

const form = reactive({
  id: null,
  name: "",
  code: "",
  department_id: null,
  description: "",
  is_active: true,
  sort_order: 0,
  permissions: [],
});

const perms = computed(() => session.meta?.permissions || {});
const canManage = computed(() => Boolean(perms.value.can_manage_positions));
const departments = computed(() => session.meta?.departments || []);
const catalog = computed(() => session.meta?.permission_catalog || []);

// Department filter (also accepts ?department_id=<id> from the department page).
const filterDepartment = ref(route.query.department_id ? String(route.query.department_id) : "all");
const filteredRows = computed(() => {
  if (filterDepartment.value === "all") return rows.value;
  if (filterDepartment.value === "general") {
    return rows.value.filter((row) => !row.department_id);
  }
  const deptId = Number(filterDepartment.value);
  return rows.value.filter((row) => row.department_id === deptId);
});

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

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/positions");
    rows.value = response.data.items;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    id: null, name: "", code: "", department_id: null, description: "",
    is_active: true, sort_order: 0, permissions: [],
  });
  dialogOpen.value = true;
}

function openEdit(row) {
  dialogMode.value = "edit";
  Object.assign(form, {
    id: row.id,
    name: row.name,
    code: row.code || "",
    department_id: row.department_id || null,
    description: row.description || "",
    is_active: Boolean(row.is_active),
    sort_order: row.sort_order || 0,
    permissions: [...(row.permissions || [])],
  });
  dialogOpen.value = true;
}

async function save() {
  if (!form.name.trim()) {
    ElMessage.warning("请填写岗位名称");
    return;
  }
  busy.value = true;
  try {
    const payload = {
      name: form.name.trim(),
      code: form.code.trim(),
      department_id: form.department_id || null,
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
    await load();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function toggle(row) {
  try {
    await api.post(`/positions/${row.id}/toggle`, {});
    ElMessage.success("岗位状态已更新。");
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `删除岗位「${row.name}」？岗位上的权限规则将一并移除。`,
      "删除岗位",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  try {
    const response = await api.del(`/positions/${row.id}`);
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">岗位管理</h1>
        <div class="page-subtitle">岗位 = 公司职能权限包 · 归属部门的岗位适用于该部门及其下级部门（留空为通用岗位）；权限链路：上级部门 → 本部门 → 岗位 → 个人特例</div>
      </div>
      <div class="page-actions">
        <el-button v-if="canManage" type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>新建岗位
        </el-button>
      </div>
    </div>

    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="按公司职能配置岗位：合同业务权限与系统维护权限（用户/部门/岗位/流程/字典/公司/邮件/日志）均可按岗位或部门授予，系统管理不再由角色独占；预置通用岗位「系统管理员」默认绑定 admin 账号。岗位归属某部门时，适用于该部门及其下级部门；留空为通用岗位（全部部门）。岗位规则覆盖部门规则，规则支持「允许」与「禁止」。"
      style="margin-bottom: 14px"
    />

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Postcard /></el-icon>岗位列表</span>
        <div class="pos-toolbar">
          <el-select v-model="filterDepartment" size="small" style="width: 170px">
            <el-option label="全部岗位" value="all" />
            <el-option label="通用岗位" value="general" />
            <el-option v-for="d in departments" :key="d.id" :label="d.label || d.name" :value="String(d.id)" />
          </el-select>
          <span class="tool-hint">共 {{ filteredRows.length }} / {{ rows.length }} 个岗位</span>
        </div>
      </div>
      <el-table :data="filteredRows" empty-text="暂无岗位">
        <el-table-column prop="name" label="岗位名称" min-width="160">
          <template #default="{ row }"><strong>{{ row.name }}</strong></template>
        </el-table-column>
        <el-table-column label="岗位编码" width="130">
          <template #default="{ row }"><span class="mono">{{ row.code || "-" }}</span></template>
        </el-table-column>
        <el-table-column label="所属部门" width="170">
          <template #default="{ row }">
            <el-tag v-if="!row.department_id" size="small" type="info" effect="plain">通用</el-tag>
            <template v-else>
              <span>{{ row.department_name || "-" }}</span>
              <el-tag size="small" type="info" effect="plain" style="margin-left: 6px">含下级</el-tag>
            </template>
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
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
            <el-button link type="danger" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dialogOpen" :title="dialogMode === 'create' ? '新建岗位' : '编辑岗位'" width="760px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="岗位名称" required>
              <el-input v-model="form.name" placeholder="例如：合同专员" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="岗位编码">
              <el-input v-model="form.code" placeholder="选填，例如：CONTRACT_SPECIALIST" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="所属部门">
              <el-select v-model="form.department_id" clearable filterable placeholder="通用岗位（适用于所有部门）" style="width: 100%">
                <el-option v-for="d in departments" :key="d.id" :label="d.label || d.name" :value="d.id" />
              </el-select>
              <div class="tool-hint">留空为通用岗位（全部部门可选）；指定部门后，适用于该部门及其下级部门的用户</div>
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
      <div v-if="rulesEmpty" class="empty-state">该岗位未配置特殊规则，全部继承角色与部门。</div>
      <template v-else>
        <el-alert type="info" :closable="false" show-icon title="「允许」授予权限，「禁止」收回权限；岗位规则优先于角色与部门规则。" style="margin-bottom: 12px" />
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
