<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "../api";
import { usePermissions } from "../permissions";
import { useRowBusy, useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const router = useRouter();
const rows = ref([]);
const { isBusy, run: runRow } = useRowBusy();
const options = ref({ contract_types: [], departments: [], roles: [] });
const dialogOpen = ref(false);
const busy = ref(false);
const form = reactive({ name: "", contract_type: "", description: "" });

const types = computed(() => options.value.contract_types || []);
const { can } = usePermissions();
const canManageFlows = computed(() => can("flow:manage"));

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/flows");
  if (isStale()) return;
  rows.value = response.data.items;
  options.value = response.data.options;
});

function openCreate() {
  Object.assign(form, { name: "", contract_type: "", description: "" });
  dialogOpen.value = true;
}

async function save() {
  const fieldError = firstFieldError(form, { name: "流程名称" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!form.name.trim() || !form.contract_type) {
    ElMessage.warning("请填写流程名称并选择合同类型");
    return;
  }
  busy.value = true;
  try {
    const response = await api.post("/flows", {
      name: form.name.trim(),
      contract_type: form.contract_type,
      description: form.description,
    });
    ElMessage.success(response.message);
    dialogOpen.value = false;
    router.push(`/admin/flows/${response.data.id}`);
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

async function toggle(row) {
  await runRow(row, "toggle", async () => {
    try {
      const response = await api.post(`/flows/${row.id}/toggle`, {});
      row.is_active = response.data?.is_active ?? !row.is_active;
      ElMessage.success(response.message);
      refresh();
    } catch (error) {
      ElMessage.error(error.message);
    }
  });
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `删除流程「${row.name}」？已发起的审批不受影响。`,
      "删除流程",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runRow(row, "remove", async () => {
    try {
      const response = await api.del(`/flows/${row.id}`);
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
        <div class="page-heading-title">审批流程</div>
        <div class="page-heading-sub">按合同类型匹配审批流程，停用后回退默认流程</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-button v-if="canManageFlows" type="primary" @click="openCreate"><el-icon><Plus /></el-icon>新建流程</el-button>
      </div>
    </div>

    <div class="inline-note">流程匹配说明 <HintTip content="流程按「合同类型」匹配（default 为兜底流程）；外部登记合同单独走「外部合同审批」流程（按来源匹配，不区分类型）。节点按顺序依次审批；停用后新提交的合同将回退到 default 流程。修改流程不影响已发起的审批。" /></div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Share /></el-icon>流程列表</span>
        <span class="tool-hint">共 {{ rows.length }} 个流程</span>
      </div>
      <DataTable :loading="loading" :data="rows" empty-text="暂无流程">
        <el-table-column prop="name" label="流程名称" min-width="170">
          <template #default="{ row }"><strong>{{ row.name }}</strong></template>
        </el-table-column>
        <el-table-column label="适用合同类型" width="170">
          <template #default="{ row }">
            <el-tag v-if="row.source === 'external'" size="small" type="warning" effect="plain">外部合同（全部类型）</el-tag>
            <template v-else>
              <code class="mono">{{ row.contract_type }}</code>
              <el-tag v-if="row.contract_type === 'default'" size="small" type="warning" effect="plain" style="margin-left: 6px">兜底</el-tag>
            </template>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="说明" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">{{ row.description || "-" }}</template>
        </el-table-column>
        <el-table-column label="节点数" width="90" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.node_count }}</span></template>
        </el-table-column>
        <el-table-column label="部门节点" width="100" align="right">
          <template #default="{ row }"><span class="num-strong">{{ row.dept_node_count || 0 }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? "启用" : "停用" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="210" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push(`/admin/flows/${row.id}`)">{{ canManageFlows ? "设计流程" : "查看流程" }}</el-button>
            <template v-if="canManageFlows">
              <el-button link :loading="isBusy(row, 'toggle')" :disabled="isBusy(row, 'toggle') || isBusy(row, 'remove')" @click="toggle(row)">{{ row.is_active ? "停用" : "启用" }}</el-button>
              <el-button link type="danger" :loading="isBusy(row, 'remove')" :disabled="isBusy(row, 'toggle') || isBusy(row, 'remove')" @click="remove(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </DataTable>
    </div>

    <el-dialog v-model="dialogOpen" title="新建审批流程" width="520px">
      <el-form label-position="top">
        <el-form-item label="流程名称" required>
          <el-input v-model="form.name" placeholder="例如：采购合同审批流程" />
        </el-form-item>
        <el-form-item label="适用合同类型" required>
          <el-select v-model="form.contract_type" placeholder="请选择" style="width: 100%">
            <el-option label="default（兜底流程）" value="default" />
            <el-option label="外部合同（全部类型）" value="__external__" />
            <el-option v-for="t in types" :key="t.value" :label="t.label" :value="t.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" type="textarea" :rows="2" placeholder="可选" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">创建流程</el-button>
      </template>
    </el-dialog>
  </div>
</template>
