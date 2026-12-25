<script setup>
import { computed, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "../api";
import { usePermissions } from "../permissions";
import PermissionPicker from "../components/PermissionPicker.vue";
import { useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const rows = ref([]);
const { loading, refreshing, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/admin/roles");
  if (isStale()) return;
  rows.value = response.data.items || [];
});

const { can } = usePermissions();
const canManage = computed(() => can("role:manage"));

const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);
const form = reactive({
  role: "",
  name: "",
  description: "",
  permissions: [],
  sort_order: 0,
  is_active: true,
});
const isAdminRole = computed(() => dialogMode.value === "edit" && form.role === "admin");

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    role: "",
    name: "",
    description: "",
    permissions: [],
    sort_order: (rows.value.length + 1) * 10,
    is_active: true,
  });
  dialogOpen.value = true;
}

function openEdit(row) {
  dialogMode.value = "edit";
  Object.assign(form, {
    role: row.role,
    name: row.name,
    description: row.description || "",
    permissions: [...(row.permissions || [])],
    sort_order: row.sort_order || 0,
    is_active: row.is_active,
  });
  dialogOpen.value = true;
}

async function save() {
  if (dialogMode.value === "create" && !/^[a-z][a-z0-9_]{1,29}$/.test(form.role.trim())) {
    ElMessage.warning("角色标识需以小写字母开头，仅含小写字母、数字、下划线，长度 2-30 位");
    return;
  }
  if (!form.name.trim()) {
    ElMessage.warning("请填写角色名称");
    return;
  }
  busy.value = true;
  try {
    const payload = {
      name: form.name.trim(),
      description: form.description.trim(),
      permissions: form.permissions,
      sort_order: Number(form.sort_order) || 0,
      is_active: form.is_active,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/admin/roles", { ...payload, role: form.role.trim() })
      : await api.put(`/admin/roles/${form.role}`, payload);
    ElMessage.success(response.message);
    dialogOpen.value = false;
    refresh();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `删除角色「${row.name}」？该角色未分配给任何用户时才能删除。`,
      "删除角色",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  try {
    const response = await api.del(`/admin/roles/${row.role}`);
    ElMessage.success(response.message);
    refresh();
  } catch (error) {
    ElMessage.error(error.message);
  }
}
</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">角色管理</div>
        <div class="page-heading-sub">
          维护角色功能权限包；用户可同时挂多个角色，功能权限取并集，角色不携带数据范围
        </div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate"><el-icon><Plus /></el-icon>新建角色</el-button>
      </div>
    </div>

    <div class="inline-note">
      角色只负责正向功能授权（能做什么），不再承担数据范围（看哪些合同）。
      <HintTip content="生效规则：功能权限 = 用户所有启用角色包的并集（写/管理权限自动包含读权限），仅内置 admin 为超级管理员兜底；数据范围由部门/职位/用户的数据范围策略取最高，默认仅本人经办及被授权合同；单个合同的例外在合同详情「归属与授权范围」中配置。停用角色后该角色包不再生效，但保留配置。" />
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Key /></el-icon>角色权限包</span>
        <span class="tool-hint">共 {{ rows.length }} 个角色</span>
      </div>
      <DataTable :loading="loading" :data="rows" empty-text="暂无角色">
        <el-table-column label="角色名称" min-width="160">
          <template #default="{ row }">
            <strong>{{ row.name }}</strong>
            <el-tag v-if="row.is_builtin" size="small" effect="plain" style="margin-left: 6px">内置</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="role" label="角色标识" width="130">
          <template #default="{ row }"><span class="mono">{{ row.role }}</span></template>
        </el-table-column>
        <el-table-column prop="description" label="说明" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">{{ row.description || "-" }}</template>
        </el-table-column>
        <el-table-column label="权限包" width="110">
          <template #default="{ row }">
            <el-tag v-if="row.role === 'admin'" size="small" type="warning" effect="plain">全部权限</el-tag>
            <span v-else>{{ row.permission_count }} 项</span>
          </template>
        </el-table-column>
        <el-table-column label="使用人数" width="100">
          <template #default="{ row }">{{ row.user_count }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" align="right">
          <template #default="{ row }">
            <template v-if="canManage">
              <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button
                v-if="!row.is_builtin"
                link
                type="danger"
                @click="remove(row)"
              >删除</el-button>
            </template>
            <span v-else class="tool-hint">只读</span>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog
      v-model="dialogOpen"
      :title="dialogMode === 'create' ? '新建角色权限包' : '编辑角色权限包'"
      width="760px"
      destroy-on-close
    >
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :xs="24" :sm="12">
            <el-form-item label="角色标识" :required="dialogMode === 'create'">
              <el-input
                v-model="form.role"
                :disabled="dialogMode === 'edit'"
                placeholder="如 auditor、project_manager"
              />
              <div class="tool-hint">创建后不可修改；用于用户数据、审批流程与日志标识。</div>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="角色名称" required>
              <el-input v-model="form.name" placeholder="如 审计员" maxlength="30" show-word-limit />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="说明">
              <el-input v-model="form.description" placeholder="说明该角色适用的岗位或职责范围" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="排序">
              <el-input-number v-model="form.sort_order" :min="0" :max="999" controls-position="right" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="启用">
              <el-switch v-model="form.is_active" :disabled="isAdminRole" />
              <span class="tool-hint" style="margin-left: 8px">
                {{ isAdminRole ? "管理员角色固定启用" : "停用后该角色包不再生效" }}
              </span>
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="权限包（仅正向授权）">
              <div v-if="isAdminRole" class="tool-hint">
                管理员角色固定拥有全部权限（含后续新增权限键），无需逐项配置。
              </div>
              <PermissionPicker v-else v-model="form.permissions" />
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
