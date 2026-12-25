<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, session } from "../api";
import { usePermissions } from "../permissions";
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
  data_scope: "self",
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

const { can, isAdmin, dataScope } = usePermissions();
const canManage = computed(() => can("position:manage"));
const departments = computed(() => session.meta?.departments || []);
const SCOPE_RANK = { self: 0, department: 1, department_tree: 2, all: 3 };
const scopeOptions = computed(() => {
  const ownRank = SCOPE_RANK[dataScope.value] ?? 0;
  return (session.meta?.data_scope_options || []).map((opt) => ({
    ...opt,
    disabled: !isAdmin.value && (SCOPE_RANK[opt.value] ?? 0) > ownRank,
  }));
});
function scopeLabel(value) {
  return scopeOptions.value.find((item) => item.value === value)?.label || value || "仅本人";
}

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

const { loading, refreshing, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/positions");
  if (isStale()) return;
  rows.value = response.data.items;
});

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    id: null, name: "", code: "", scope: "shared", department_id: null,
    description: "", is_active: true, sort_order: 0, data_scope: "self",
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
    data_scope: row.data_scope || "self",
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
      data_scope: form.data_scope,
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
      `删除职位「${row.name}」？该职位的数据范围配置将一并移除。`,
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
      <div class="page-heading-main">
        <div class="page-heading-title">职位管理</div>
        <div class="page-heading-sub">职位是组织属性，只影响任职关系与数据范围，不再配置功能权限</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>新建职位
        </el-button>
      </div>
    </div>

    <div class="inline-note">职位配置说明 <HintTip content="职位分三种归属：部门通用（所有部门都可担任）、部门独有（仅所属部门及其下级部门可担任）、独立于部门（不归属部门体系，任意部门用户可担任）。功能权限（菜单、按钮、操作）统一由角色包授予；职位只负责组织归属与数据范围策略。数据范围命中多条时取最高：职位 / 部门 / 用户三类主体。合同级授权请到合同详情页的「归属与授权范围」配置。" /></div>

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
        <el-table-column label="数据范围" min-width="180">
          <template #default="{ row }">
            <el-tag size="small" type="success" effect="plain">{{ scopeLabel(row.data_scope) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="说明" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">{{ row.description || "-" }}</template>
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
            <el-form-item label="数据范围">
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
                仅控制该职位任职者可见的合同范围，不授予功能权限。当前账号可设置的最高范围为「{{ scopeLabel(dataScope) }}」<template v-if="!isAdmin">，更高选项仅管理员可选</template>。
              </div>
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
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.pos-toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
</style>
