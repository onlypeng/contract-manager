<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, session } from "../api";
import { usePermissions } from "../permissions";
import { useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const router = useRouter();
const rows = ref([]);
const { isBusy, run: runRow } = useRowBusy();
const choices = ref([]);
const users = ref([]);

const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);
const form = reactive({
  id: null, name: "", code: "", parent_id: null, manager_id: null,
  description: "", is_active: true, sort_order: 0, sync_names: false,
  data_scope: "self",
});

const { can, isAdmin, dataScope } = usePermissions();
const canManage = computed(() => can("department:manage"));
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

const deleteOpen = ref(false);
const deleting = ref(null);
const references = ref({ children: 0, users: 0, contracts: 0, flow_nodes: 0 });
const migrateTo = ref("");

const totalRefs = computed(() => {
  const refs = references.value || {};
  return (refs.children || 0) + (refs.users || 0) + (refs.contracts || 0) + (refs.flow_nodes || 0);
});

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/departments");
  if (isStale()) return;
  rows.value = response.data.items;
  choices.value = response.data.choices;
  users.value = response.data.users;
});

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    id: null, name: "", code: "", parent_id: null, manager_id: null,
    description: "", is_active: true, sort_order: 0, sync_names: false,
    data_scope: "self",
  });
  dialogOpen.value = true;
}

function openEdit(row) {
  dialogMode.value = "edit";
  Object.assign(form, {
    id: row.id,
    name: row.name,
    code: row.code || "",
    parent_id: row.parent_id || null,
    manager_id: row.manager_id || null,
    description: row.description || "",
    is_active: Boolean(row.is_active),
    sort_order: row.sort_order || 0,
    sync_names: false,
    data_scope: row.data_scope || "self",
  });
  dialogOpen.value = true;
}

async function save() {
  const fieldError = firstFieldError(form, { name: "部门名称", code: "部门编码" }, { name: 50 });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!form.name.trim()) {
    ElMessage.warning("请填写部门名称");
    return;
  }
  busy.value = true;
  try {
    const payload = {
      name: form.name.trim(),
      code: form.code,
      parent_id: form.parent_id,
      manager_id: form.manager_id,
      description: form.description,
      is_active: form.is_active,
      sort_order: Number(form.sort_order) || 0,
      sync_names: form.sync_names,
      data_scope: form.data_scope,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/departments", payload)
      : await api.put(`/departments/${form.id}`, payload);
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
        ? `停用后「${row.name}」不再出现在选择列表中，已有关联数据不受影响。`
        : `启用后「${row.name}」重新出现在选择列表中。`,
      row.is_active ? "停用部门" : "启用部门",
      { confirmButtonText: row.is_active ? "停用" : "启用", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "toggle", async () => {
    try {
      const response = await api.post(`/departments/${row.id}/toggle`, {});
      row.is_active = response.data?.is_active ?? !row.is_active;
      ElMessage.success(response.message);
      refresh();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function openDelete(row) {
  await runRow(row, "delete", async () => {
    deleting.value = row;
    migrateTo.value = "";
    try {
      const response = await api.get(`/departments/${row.id}`);
      references.value = response.data.references;
      choices.value = response.data.choices;
    } catch (error) {
      references.value = { children: 0, users: row.user_count || 0, contracts: row.contract_count || 0, flow_nodes: 0 };
    }
    deleteOpen.value = true;
  });
}

async function confirmDelete() {
  if (!deleting.value) return;
  if (totalRefs.value && !migrateTo.value) {
    ElMessage.warning("请选择迁移目标");
    return;
  }
  busy.value = true;
  try {
    const response = await api.del(`/departments/${deleting.value.id}`, { migrate_to: migrateTo.value });
    ElMessage.success(response.message);
    deleteOpen.value = false;
    const removedId = deleting.value.id;
    rows.value = rows.value.filter((item) => item.id !== removedId);
    refresh();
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
        <div class="page-heading-title">部门管理</div>
        <div class="page-heading-sub">维护组织层级与部门数据范围，部门不再配置功能权限</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate"><el-icon><Plus /></el-icon>新建部门</el-button>
      </div>
    </div>

    <div class="inline-note">部门配置说明 <HintTip content="部门用于组织层级、负责人、专属职位与数据范围策略；功能权限统一由角色包授予，职位负责组织归属，部门与职位的数据范围策略按本部门/下级部门生效，命中多条时取最高。删除部门前必须把用户、合同、审批节点迁移到其他部门；改名可选择同步已关联记录。" /></div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><OfficeBuilding /></el-icon>部门列表</span>
        <span class="tool-hint">共 {{ rows.length }} 个部门</span>
      </div>
      <DataTable :loading="loading" :data="rows" empty-text="暂无部门">
        <el-table-column label="部门名称" min-width="180">
          <template #default="{ row }">
            <span :style="{ paddingLeft: (row.depth || 0) * 18 + 'px' }">
              <strong>{{ row.name }}</strong>
              <el-tag v-if="!row.is_active" size="small" type="info" style="margin-left: 8px">停用</el-tag>
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="code" label="编码" width="110">
          <template #default="{ row }"><span class="mono">{{ row.code || "-" }}</span></template>
        </el-table-column>
        <el-table-column prop="parent_name" label="上级部门" width="140">
          <template #default="{ row }">{{ row.parent_name || "-" }}</template>
        </el-table-column>
        <el-table-column prop="manager_name" label="负责人" width="120">
          <template #default="{ row }">{{ row.manager_name || "未设置" }}</template>
        </el-table-column>
        <el-table-column label="用户" width="80" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.user_count }}</span></template>
        </el-table-column>
        <el-table-column label="职位" width="90" align="right">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              :disabled="!row.position_count"
              @click="router.push({ path: '/admin/positions', query: { department_id: row.id } })"
            >
              {{ row.position_count || 0 }}
            </el-button>
          </template>
        </el-table-column>
        <el-table-column label="合同" width="80" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.contract_count }}</span></template>
        </el-table-column>
        <el-table-column label="数据范围" width="180">
          <template #default="{ row }">
            <el-tag size="small" type="success" effect="plain">{{ scopeLabel(row.data_scope) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column v-if="canManage" label="操作" width="190" align="right">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="isBusy(row)" @click="openEdit(row)">编辑</el-button>
            <el-button link :loading="isBusy(row, 'toggle')" :disabled="isBusy(row, 'toggle') || isBusy(row, 'delete')" @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
            <el-button link type="danger" :loading="isBusy(row, 'delete')" :disabled="isBusy(row, 'toggle') || isBusy(row, 'delete')" @click="openDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog v-model="dialogOpen" :title="dialogMode === 'create' ? '新建部门' : '编辑部门'" width="760px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="部门名称" required>
              <el-input v-model="form.name" maxlength="50" show-word-limit />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="部门编码">
              <el-input v-model="form.code" placeholder="可选，需唯一" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="上级部门">
              <el-select v-model="form.parent_id" clearable placeholder="顶级部门" style="width: 100%">
                <el-option
                  v-for="d in choices.filter((item) => item.id !== form.id)"
                  :key="d.id"
                  :label="d.label"
                  :value="d.id"
                />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="部门负责人">
              <el-select v-model="form.manager_id" clearable filterable placeholder="未设置" style="width: 100%">
                <el-option v-for="u in users" :key="u.id" :label="u.display_name" :value="u.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="排序值">
              <el-input-number v-model="form.sort_order" :min="0" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="状态">
              <el-switch v-model="form.is_active" active-text="启用" inactive-text="停用" />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="描述">
              <el-input v-model="form.description" type="textarea" :rows="2" placeholder="可选" />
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
                对本部门及全部下级部门成员生效；只决定可见合同范围，不授予功能权限。当前账号可设置的最高范围为「{{ scopeLabel(dataScope) }}」<template v-if="!isAdmin">，更高选项仅管理员可选</template>。
              </div>
            </el-form-item>
          </el-col>
        </el-row>
        <el-checkbox v-if="dialogMode === 'edit'" v-model="form.sync_names">
          改名后同步更新用户与合同中的部门名称
        </el-checkbox>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="deleteOpen" title="删除部门" width="500px">
      <el-alert
        type="error"
        :closable="false"
        show-icon
        :title="totalRefs
          ? `该部门仍被引用：下级 ${references.children || 0}、用户 ${references.users || 0}、合同 ${references.contracts || 0}、审批节点 ${references.flow_nodes || 0}。请选择迁移目标。`
          : '该部门暂无关联数据，删除后不可恢复。'"
        style="margin-bottom: 14px"
      />
      <el-form v-if="totalRefs" label-position="top">
        <el-form-item label="迁移到" required>
          <el-select v-model="migrateTo" placeholder="选择目标部门" style="width: 100%">
            <el-option label="无（清空关联，设为未分配）" value="__none__" />
            <el-option
              v-for="d in choices.filter((item) => item.id !== deleting?.id)"
              :key="d.id"
              :label="d.label"
              :value="String(d.id)"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="deleteOpen = false">取消</el-button>
        <el-button type="danger" :loading="busy" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>
