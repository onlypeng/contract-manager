<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, session } from "../api";

const loading = ref(false);
const rows = ref([]);
const departments = ref([]);
const genders = ref([]);
const roleLabels = {
  admin: "管理员",
  legal: "法务",
  business: "业务发起人",
  approver: "审批人",
  viewer: "只读",
};

const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);
const form = reactive({
  id: null,
  username: "",
  display_name: "",
  password: "",
  role: "business",
  department_id: null,
  gender: "",
  original_location: "",
  email: "",
});

const resetOpen = ref(false);
const resetTarget = ref(null);
const resetPassword = ref("");

const currentUserId = computed(() => session.user?.id);

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/admin/users");
    rows.value = response.data.items;
    departments.value = response.data.departments;
    genders.value = response.data.genders;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    id: null, username: "", display_name: "", password: "", role: "business",
    department_id: null, gender: "", original_location: "", email: "",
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
    role: row.role,
    department_id: row.department_id || null,
    gender: row.gender || "",
    original_location: row.original_location || "",
    email: row.email || "",
  });
  dialogOpen.value = true;
}

async function save() {
  busy.value = true;
  try {
    const payload = {
      username: form.username,
      display_name: form.display_name,
      password: form.password,
      role: form.role,
      department_id: form.department_id,
      gender: form.gender,
      original_location: form.original_location,
      email: form.email,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/admin/users", payload)
      : await api.put(`/admin/users/${form.id}`, payload);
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
  try {
    const response = await api.post(`/admin/users/${row.id}/toggle`, {});
    ElMessage.success(response.message);
    await load();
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

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">用户与角色</h1>
        <div class="page-subtitle">管理系统账号、角色与启停状态</div>
      </div>
      <div class="page-actions">
        <el-button type="primary" @click="openCreate"><el-icon><Plus /></el-icon>新建用户</el-button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><UserFilled /></el-icon>用户列表</span>
        <span class="tool-hint">共 {{ rows.length }} 个账号</span>
      </div>
      <el-table :data="rows" empty-text="暂无用户">
        <el-table-column prop="username" label="用户名" width="130">
          <template #default="{ row }"><span class="mono">{{ row.username }}</span></template>
        </el-table-column>
        <el-table-column prop="display_name" label="姓名" width="120">
          <template #default="{ row }"><strong>{{ row.display_name }}</strong></template>
        </el-table-column>
        <el-table-column label="角色" width="120">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ roleLabels[row.role] || row.role }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="部门" width="120">
          <template #default="{ row }">{{ row.dept_name || row.department || "-" }}</template>
        </el-table-column>
        <el-table-column label="性别" width="80">
          <template #default="{ row }">
            {{ genders.find((g) => g.value === row.gender)?.label || "-" }}
          </template>
        </el-table-column>
        <el-table-column label="原件存放位置" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">{{ row.original_location || "-" }}</template>
        </el-table-column>
        <el-table-column label="邮箱" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">{{ row.email || "-" }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link @click="openReset(row)">重置密码</el-button>
            <el-button
              link
              :type="row.is_active ? 'danger' : 'success'"
              :disabled="row.id === currentUserId"
              @click="toggle(row)"
            >{{ row.is_active ? "停用" : "启用" }}</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dialogOpen" :title="dialogMode === 'create' ? '新建用户' : '编辑用户'" width="560px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="用户名" :required="dialogMode === 'create'">
              <el-input v-model="form.username" :disabled="dialogMode === 'edit'" placeholder="登录账号" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="姓名" required>
              <el-input v-model="form.display_name" placeholder="真实姓名" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item :label="dialogMode === 'create' ? '初始密码' : '重置密码（留空不改）'">
              <el-input v-model="form.password" type="password" show-password placeholder="至少 6 位" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="角色" required>
              <el-select v-model="form.role" style="width: 100%">
                <el-option v-for="(label, value) in roleLabels" :key="value" :label="label" :value="value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="部门">
              <el-select v-model="form.department_id" clearable placeholder="未分配" style="width: 100%">
                <el-option v-for="d in departments" :key="d.id" :label="d.name" :value="d.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="性别">
              <el-select v-model="form.gender" clearable placeholder="未填写" style="width: 100%">
                <el-option v-for="g in genders" :key="g.value" :label="g.label" :value="g.value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="纸质原件默认存放位置">
              <el-input v-model="form.original_location" placeholder="例如：总部档案室 A 柜；留空则按部门+姓名自动生成" />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="邮箱（审批完成通知用）">
              <el-input v-model="form.email" placeholder="例如：name@example.com；启用 SMTP 后可接收通知邮件" />
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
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
