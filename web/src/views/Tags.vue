<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, session } from "../api";

const router = useRouter();
const loading = ref(false);
const rows = ref([]);
const totalLinks = ref(0);
const groupNames = ref([]);
const groupFilter = ref("");

const dialogOpen = ref(false);
const dialogMode = ref("create");
const busy = ref(false);
const form = reactive({
  id: null,
  name: "",
  group_name: "",
  description: "",
  is_active: true,
  sort_order: 0,
  sync_contracts: false,
});
const linked = ref(0);

const deleteOpen = ref(false);
const deleting = ref(null);
const removeLinks = ref(false);

const canManage = computed(() => session.meta?.permissions?.can_manage_tags);
const activeCount = computed(() => rows.value.filter((t) => t.is_active).length);
const visibleRows = computed(() =>
  groupFilter.value
    ? rows.value.filter((row) => (row.group_name || "") === groupFilter.value)
    : rows.value
);

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/tags");
    rows.value = response.data.items;
    totalLinks.value = response.data.total_links || 0;
    // Use the group master list, not only groups that already have tags —
    // otherwise a newly created group stays invisible until a tag uses it.
    const fromMaster = (session.meta?.groups || []).map((group) => group.name);
    const fromTags = (response.data.groups || []).map((group) => group.name);
    groupNames.value = [...new Set([...fromMaster, ...fromTags].filter(Boolean))];
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  dialogMode.value = "create";
  Object.assign(form, {
    id: null,
    name: "",
    group_name: groupFilter.value || "",
    description: "",
    is_active: true,
    sort_order: rows.value.length,
    sync_contracts: false,
  });
  linked.value = 0;
  dialogOpen.value = true;
}

async function openEdit(row) {
  dialogMode.value = "edit";
  try {
    const response = await api.get(`/tags/${row.id}`);
    const tag = response.data.tag;
    Object.assign(form, {
      id: tag.id,
      name: tag.name,
      group_name: tag.group_name || "",
      description: tag.description || "",
      is_active: Boolean(tag.is_active),
      sort_order: tag.sort_order || 0,
      sync_contracts: false,
    });
    linked.value = response.data.linked || 0;
    dialogOpen.value = true;
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function save() {
  if (!form.name.trim()) {
    ElMessage.warning("请填写标签名称");
    return;
  }
  busy.value = true;
  try {
    const payload = {
      name: form.name.trim(),
      group_name: (form.group_name || "").trim(),
      description: form.description,
      is_active: form.is_active,
      sort_order: Number(form.sort_order) || 0,
      sync_contracts: form.sync_contracts,
    };
    const response = dialogMode.value === "create"
      ? await api.post("/tags", payload)
      : await api.put(`/tags/${form.id}`, payload);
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
    const response = await api.post(`/tags/${row.id}/toggle`, {});
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function openDelete(row) {
  deleting.value = row;
  removeLinks.value = false;
  deleteOpen.value = true;
}

async function confirmDelete() {
  if (!deleting.value) return;
  if (deleting.value.contract_count && !removeLinks.value) {
    ElMessage.warning("请勾选「同时从合同中移除该标签」后再删除");
    return;
  }
  busy.value = true;
  try {
    const response = await api.del(`/tags/${deleting.value.id}`, {
      force: Boolean(deleting.value.contract_count && removeLinks.value),
    });
    ElMessage.success(response.message);
    deleteOpen.value = false;
    await load();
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
      <div class="page-actions">
        <el-button v-if="canManage" type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>新建标签
        </el-button>
      </div>
    </div>

    <div class="stat-grid stat-grid-3">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div><div class="stat-value">{{ rows.length }}</div><div class="stat-label">标签总数</div></div>
          <div class="stat-icon"><el-icon><PriceTag /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-green">
        <div class="stat-top">
          <div><div class="stat-value">{{ activeCount }}</div><div class="stat-label">已启用</div></div>
          <div class="stat-icon"><el-icon><CircleCheck /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-amber">
        <div class="stat-top">
          <div><div class="stat-value">{{ totalLinks }}</div><div class="stat-label">已打标签关联数</div></div>
          <div class="stat-icon"><el-icon><CollectionTag /></el-icon></div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><PriceTag /></el-icon>标签列表</span>
        <span class="tool-hint">标签可按分组归类展示；分组只用于标签归类，与合同的「分组」相互独立</span>
        <el-select
          v-model="groupFilter"
          clearable
          placeholder="全部分组"
          size="small"
          style="width: 170px; margin-left: auto"
        >
          <el-option label="未分组" value="__none__" />
          <el-option v-for="name in groupNames" :key="name" :label="name" :value="name" />
        </el-select>
      </div>
      <el-table :data="visibleRows" empty-text="暂无标签">
        <el-table-column label="分组" width="130">
          <template #default="{ row }">
            <el-tag v-if="row.group_name" size="small" type="info" effect="plain">{{ row.group_name }}</el-tag>
            <span v-else class="tool-hint">未分组</span>
          </template>
        </el-table-column>
        <el-table-column label="标签" min-width="180">
          <template #default="{ row }">
            <el-tag :type="row.is_active ? 'primary' : 'info'" effect="plain">{{ row.name }}</el-tag>
            <div v-if="row.description" class="tool-hint" style="margin-top: 4px">{{ row.description }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="使用合同数" width="110" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.contract_count || 0 }}</span></template>
        </el-table-column>
        <el-table-column prop="sort_order" label="排序" width="80" align="right" />
        <el-table-column label="操作" width="220" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push({ path: '/contracts', query: { tag: row.name } })">查看</el-button>
            <template v-if="canManage">
              <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button link @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
              <el-button link type="danger" @click="openDelete(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dialogOpen" :title="dialogMode === 'create' ? '新建标签' : '编辑标签'" width="520px">
      <el-form label-position="top">
        <el-form-item label="标签名称" required>
          <el-input v-model="form.name" maxlength="50" show-word-limit placeholder="例如：SCR催化剂 / 年度框架" />
        </el-form-item>
        <el-form-item label="分组">
          <el-select
            v-model="form.group_name"
            filterable
            allow-create
            default-first-option
            clearable
            placeholder="可选，例如：固废种类 / 业务分类"
            style="width: 100%"
          >
            <el-option v-for="name in groupNames" :key="name" :label="name" :value="name" />
          </el-select>
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="2" placeholder="可选，方便识别用途" />
        </el-form-item>
        <el-row :gutter="14">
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
        </el-row>
        <el-checkbox v-if="dialogMode === 'edit' && linked" v-model="form.sync_contracts">
          改名后同步更新已关联的 {{ linked }} 份合同
        </el-checkbox>
        <div v-if="dialogMode === 'edit' && linked" class="tool-hint" style="margin-top: 6px">
          已在合同中使用该标签，改名必须勾选同步，避免历史标签对不上。
        </div>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="deleteOpen" title="删除标签" width="480px">
      <el-alert
        type="error"
        :closable="false"
        show-icon
        :title="deleting?.contract_count
          ? `该标签已被 ${deleting.contract_count} 份合同使用，删除会同时从这些合同移除标签。`
          : '该标签尚未被任何合同使用，删除后不可恢复。'"
        style="margin-bottom: 14px"
      />
      <el-checkbox v-if="deleting?.contract_count" v-model="removeLinks">
        同时从 {{ deleting.contract_count }} 份合同中移除该标签
      </el-checkbox>
      <template #footer>
        <el-button @click="deleteOpen = false">取消</el-button>
        <el-button type="danger" :loading="busy" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.stat-grid-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
@media (max-width: 900px) {
  .stat-grid-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
