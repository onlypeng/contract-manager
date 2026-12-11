<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "../api";

const loading = ref(false);
const types = ref([]);
const grouped = ref({});
const activeNames = ref([]);

const typeOpen = ref(false);
const typeMode = ref("create");
const typeForm = reactive({ code: "", name: "", description: "", sort_order: 0 });

const entryOpen = ref(false);
const entryMode = ref("create");
const entryForm = reactive({
  id: null, type_code: "", type_name: "", value: "", label: "",
  sort_order: 0, is_active: true, is_default: false, remark: "",
});
const busy = ref(false);

const totals = computed(() => ({
  types: types.value.length,
  active: types.value.reduce((sum, item) => sum + (item.active_count || 0), 0),
  entries: types.value.reduce((sum, item) => sum + (item.entry_count || 0), 0),
}));

async function load() {
  loading.value = true;
  try {
    const response = await api.get("/dictionaries");
    types.value = response.data.types;
    grouped.value = response.data.grouped;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function openTypeCreate() {
  typeMode.value = "create";
  Object.assign(typeForm, { code: "", name: "", description: "", sort_order: 0 });
  typeOpen.value = true;
}

function openTypeEdit(type) {
  typeMode.value = "edit";
  Object.assign(typeForm, {
    code: type.code,
    name: type.name,
    description: type.description || "",
    sort_order: type.sort_order || 0,
  });
  typeOpen.value = true;
}

async function saveType() {
  busy.value = true;
  try {
    const payload = {
      code: typeForm.code.trim().toLowerCase(),
      name: typeForm.name.trim(),
      description: typeForm.description,
      sort_order: Number(typeForm.sort_order) || 0,
    };
    const response = typeMode.value === "create"
      ? await api.post("/dictionaries/types", payload)
      : await api.put(`/dictionaries/types/${typeForm.code}`, payload);
    ElMessage.success(response.message);
    typeOpen.value = false;
    await load();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function deleteType(type) {
  try {
    await ElMessageBox.confirm(
      `删除字典类型「${type.name}」前需要先清空其下所有选项。确定继续？`,
      "删除字典类型",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  try {
    const response = await api.del(`/dictionaries/types/${type.code}`);
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function openEntryCreate(type) {
  entryMode.value = "create";
  Object.assign(entryForm, {
    id: null,
    type_code: type.code,
    type_name: type.name,
    value: "",
    label: "",
    sort_order: 0,
    is_active: true,
    is_default: false,
    remark: "",
  });
  entryOpen.value = true;
}

function openEntryEdit(type, entry) {
  entryMode.value = "edit";
  Object.assign(entryForm, {
    id: entry.id,
    type_code: entry.type_code,
    type_name: type.name,
    value: entry.value,
    label: entry.label,
    sort_order: entry.sort_order || 0,
    is_active: Boolean(entry.is_active),
    is_default: Boolean(entry.is_default),
    remark: entry.remark || "",
  });
  entryOpen.value = true;
}

async function saveEntry() {
  busy.value = true;
  try {
    const payload = {
      type_code: entryForm.type_code,
      value: entryForm.value,
      label: entryForm.label,
      sort_order: Number(entryForm.sort_order) || 0,
      is_active: entryForm.is_active,
      is_default: entryForm.is_default,
      remark: entryForm.remark,
    };
    const response = entryMode.value === "create"
      ? await api.post("/dictionaries/entries", payload)
      : await api.put(`/dictionaries/entries/${entryForm.id}`, payload);
    ElMessage.success(response.message);
    entryOpen.value = false;
    await load();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function toggleEntry(entry) {
  try {
    const response = await api.post(`/dictionaries/entries/${entry.id}/toggle`, {});
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function deleteEntry(entry) {
  try {
    await ElMessageBox.confirm(`确定删除选项「${entry.label}」？此操作不可恢复。`, "删除选项", {
      confirmButtonText: "删除",
      cancelButtonText: "取消",
      type: "warning",
    });
  } catch (error) {
    return;
  }
  try {
    const response = await api.del(`/dictionaries/entries/${entry.id}`);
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
        <h1 class="page-title">数据字典</h1>
        <div class="page-subtitle">统一维护合同类型、币种、性别等枚举值，供台账、表单与统计共用</div>
      </div>
      <div class="page-actions">
        <el-button type="primary" @click="openTypeCreate"><el-icon><Collection /></el-icon>新建类型</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card tone-indigo">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.types }}</div><div class="stat-label">字典类型</div></div>
          <div class="stat-icon"><el-icon><Collection /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-green">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.active }}</div><div class="stat-label">启用选项</div></div>
          <div class="stat-icon"><el-icon><CircleCheck /></el-icon></div>
        </div>
      </div>
      <div class="stat-card tone-slate">
        <div class="stat-top">
          <div><div class="stat-value">{{ totals.entries }}</div><div class="stat-label">选项总数</div></div>
          <div class="stat-icon"><el-icon><List /></el-icon></div>
        </div>
      </div>
    </div>

    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="选项的「值」是实际存储内容（如 CNY），「显示名称」用于界面展示。停用后不再出现在下拉框中，已有数据不受影响；被数据引用的选项只能停用、不能删除。"
      style="margin-bottom: 14px"
    />

    <el-collapse v-model="activeNames" class="dict-collapse">
      <el-collapse-item v-for="type in types" :key="type.code" :name="type.code">
        <template #title>
          <div class="dict-title">
            <span class="dict-name">{{ type.name }}</span>
            <code class="dict-code">{{ type.code }}</code>
            <el-tag v-if="type.is_system" size="small" type="info" effect="plain">系统内置</el-tag>
            <span class="tool-hint">{{ type.active_count || 0 }} / {{ type.entry_count }} 项启用</span>
          </div>
        </template>

        <div class="dict-toolbar">
          <span class="tool-hint">{{ type.description || "暂无说明" }}</span>
          <div class="page-actions">
            <el-button size="small" type="primary" plain @click="openEntryCreate(type)">
              <el-icon><Plus /></el-icon>添加选项
            </el-button>
            <el-button size="small" @click="openTypeEdit(type)">编辑类型</el-button>
            <el-button v-if="!type.is_system" size="small" type="danger" plain @click="deleteType(type)">删除类型</el-button>
          </div>
        </div>

        <el-table :data="grouped[type.code] || []" size="small" empty-text="该类型暂无选项">
          <el-table-column label="显示名称" min-width="150">
            <template #default="{ row }"><strong>{{ row.label }}</strong></template>
          </el-table-column>
          <el-table-column label="值" width="140">
            <template #default="{ row }"><span class="mono">{{ row.value }}</span></template>
          </el-table-column>
          <el-table-column prop="sort_order" label="排序" width="80" />
          <el-table-column label="默认" width="80">
            <template #default="{ row }">
              <el-tag v-if="row.is_default" size="small" type="primary">默认</el-tag>
              <span v-else class="tool-hint">-</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="remark" label="备注" min-width="140">
            <template #default="{ row }">{{ row.remark || "-" }}</template>
          </el-table-column>
          <el-table-column label="操作" width="160" align="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openEntryEdit(type, row)">编辑</el-button>
              <el-button link @click="toggleEntry(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
              <el-button link type="danger" @click="deleteEntry(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-collapse-item>
    </el-collapse>

    <el-dialog v-model="typeOpen" :title="typeMode === 'create' ? '新建字典类型' : '编辑字典类型'" width="500px">
      <el-form label-position="top">
        <el-form-item v-if="typeMode === 'create'" label="类型编码" required>
          <el-input v-model="typeForm.code" placeholder="字母、数字、下划线，例如 payment_method" />
        </el-form-item>
        <el-form-item label="类型名称" required>
          <el-input v-model="typeForm.name" placeholder="例如：付款方式" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="typeForm.description" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="排序值">
          <el-input-number v-model="typeForm.sort_order" :min="0" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="typeOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="saveType">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="entryOpen" :title="`${entryMode === 'create' ? '新增' : '编辑'}选项 · ${entryForm.type_name}`" width="540px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="选项值" :required="entryMode === 'create'">
              <el-input v-model="entryForm.value" :disabled="entryMode === 'edit'" placeholder="实际存储值，例如 CNY" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="显示名称" required>
              <el-input v-model="entryForm.label" placeholder="界面展示文案" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="排序值">
              <el-input-number v-model="entryForm.sort_order" :min="0" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="状态">
              <el-switch v-model="entryForm.is_active" active-text="启用" inactive-text="停用" />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="备注">
              <el-input v-model="entryForm.remark" placeholder="可选" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-checkbox v-model="entryForm.is_default">设为该类型的默认值（同时取消其他选项的默认）</el-checkbox>
      </el-form>
      <template #footer>
        <el-button @click="entryOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="saveEntry">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.dict-collapse { border: 0; display: grid; gap: 10px; }
.dict-collapse :deep(.el-collapse-item) {
  background: #fff;
  border: 1px solid var(--app-line);
  border-radius: 14px;
  box-shadow: var(--app-shadow);
  overflow: hidden;
}
.dict-collapse :deep(.el-collapse-item__header) {
  padding: 0 18px;
  height: 54px;
  border-bottom: 0;
  font-weight: 700;
}
.dict-collapse :deep(.el-collapse-item__wrap) { border-bottom: 0; }
.dict-collapse :deep(.el-collapse-item__content) { padding: 0; }
.dict-title { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; }
.dict-name { font-weight: 750; font-size: 14px; }
.dict-code {
  font-size: 11.5px;
  padding: 2px 7px;
  border-radius: 6px;
  background: #f1f4f8;
  color: #64748b;
}
.dict-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  padding: 10px 18px;
  border-bottom: 1px solid var(--app-line-soft);
}
</style>
