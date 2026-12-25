<script setup>
import { firstFieldError } from "../validators";
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api } from "../api";
import { usePermissions } from "../permissions";

const route = useRoute();
const router = useRouter();
const loading = ref(false);
const saving = ref(false);
const flowId = computed(() => Number(route.params.id));
const { can } = usePermissions();
const canManageFlows = computed(() => can("flow:manage"));

const form = reactive({ name: "", contract_type: "", description: "", is_active: true });
const flowSource = ref("internal");
const nodes = ref([]);
const options = reactive({ contract_types: [], departments: [], roles: [] });
const preview = ref(null);
const previewLoading = ref(false);
const previewDepartment = ref(null);

const typeOptions = computed(() => {
  if (flowSource.value === "external") {
    return [{ value: "__external__", label: "外部合同（全部类型）" }];
  }
  const list = [...(options.contract_types || [])];
  if (!list.some((t) => t.value === "default")) {
    list.unshift({ value: "default", label: "default（兜底流程）" });
  }
  if (form.contract_type && !list.some((t) => t.value === form.contract_type)) {
    list.push({ value: form.contract_type, label: `${form.contract_type}（历史值）` });
  }
  return list;
});

const FALLBACK_ROLE_LABELS = {
  admin: "管理员",
  legal: "法务",
  business: "业务发起人",
  approver: "审批人",
  viewer: "只读",
};
const roleLabels = computed(() => {
  const map = { ...FALLBACK_ROLE_LABELS };
  (options.roles || []).forEach((item) => { map[item.value] = item.label; });
  return map;
});

async function load() {
  loading.value = true;
  try {
    const [flowResponse, listResponse] = await Promise.all([
      api.get(`/flows/${flowId.value}`),
      api.get("/flows"),
    ]);
    const flow = flowResponse.data.flow;
    flowSource.value = flow.source || "internal";
    Object.assign(form, {
      name: flow.name,
      contract_type: flow.contract_type,
      description: flow.description || "",
      is_active: Boolean(flow.is_active),
    });
    nodes.value = (flowResponse.data.nodes || []).map((node) => ({
      node_name: node.node_name,
      approver_type: node.approver_type || "role",
      approver_role: node.approver_role || "legal",
      department_id: node.department_id || null,
      sign_mode: node.sign_mode || "single",
      condition_field: node.condition_field || "",
      condition_op: node.condition_op || "eq",
      condition_value: node.condition_value ?? "",
    }));
    Object.assign(options, listResponse.data.options);
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

function addNode() {
  nodes.value.push({
    node_name: `第 ${nodes.value.length + 1} 级审批`,
    approver_type: "role",
    approver_role: "legal",
    department_id: null,
    sign_mode: "single",
    condition_field: "",
    condition_op: "eq",
    condition_value: "",
  });
}

function removeNode(index) {
  nodes.value.splice(index, 1);
}

function move(index, delta) {
  const target = index + delta;
  if (target < 0 || target >= nodes.value.length) return;
  const list = [...nodes.value];
  const [item] = list.splice(index, 1);
  list.splice(target, 0, item);
  nodes.value = list;
}

async function save() {
  const fieldError = firstFieldError(form, { name: "流程名称" })
    || nodes.value.map((node) => firstFieldError(node, { node_name: "节点名称" })).find(Boolean);
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!form.name.trim() || !form.contract_type) {
    ElMessage.warning("请填写流程名称与适用合同类型");
    return;
  }
  if (!nodes.value.length) {
    ElMessage.warning("请至少添加一个审批节点");
    return;
  }
  const invalid = nodes.value.find(
    (node) => !node.node_name.trim() || (node.approver_type === "role" && !node.approver_role)
  );
  if (invalid) {
    ElMessage.warning("请补全节点名称与审批人来源");
    return;
  }
  saving.value = true;
  try {
    const response = await api.put(`/flows/${flowId.value}`, {
      name: form.name.trim(),
      contract_type: form.contract_type,
      description: form.description,
      is_active: form.is_active,
      nodes: nodes.value.map((node) => ({
        node_name: node.node_name.trim(),
        approver_type: node.approver_type,
        approver_role: node.approver_type === "role" ? node.approver_role : null,
        department_id: node.approver_type === "department_manager" ? node.department_id : null,
        sign_mode: node.sign_mode || "single",
        condition_field: node.condition_field || "",
        condition_op: node.condition_op || "eq",
        condition_value: node.condition_value ?? "",
      })),
    });
    ElMessage.success(response.message);
    router.push("/admin/flows");
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    saving.value = false;
  }
}

async function previewFlow() {
  if (!nodes.value.length) {
    ElMessage.warning("请先添加审批节点");
    return;
  }
  previewLoading.value = true;
  try {
    const payload = {
      nodes: nodes.value.map((node) => ({
        node_name: node.node_name.trim(),
        approver_type: node.approver_type,
        approver_role: node.approver_type === "role" ? node.approver_role : null,
        department_id: node.approver_type === "department_manager" ? node.department_id : null,
        sign_mode: node.sign_mode || "single",
        condition_field: node.condition_field || "",
        condition_op: node.condition_op || "eq",
        condition_value: node.condition_value ?? "",
      })),
      department_id: previewDepartment.value || null,
    };
    const response = await api.post(`/flows/${flowId.value}/preview`, payload);
    preview.value = response.data;
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    previewLoading.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">流程设计</div>
        <div class="page-heading-sub">配置审批节点、审批人与完成通知规则</div>
      </div>
      <div class="page-actions">
        <el-button @click="router.push('/admin/flows')"><el-icon><Back /></el-icon>返回列表</el-button>
        <el-button :loading="previewLoading" @click="previewFlow"><el-icon><View /></el-icon>预览审批人</el-button>
        <el-button v-if="canManageFlows" type="primary" :loading="saving" @click="save"><el-icon><Check /></el-icon>保存</el-button>
      </div>
    </div>

    <div class="panel" style="margin-bottom: 14px">
      <div class="panel-head"><span class="panel-title"><el-icon><Setting /></el-icon>基本信息</span></div>
      <div class="panel-body">
        <el-row :gutter="16">
          <el-col :xs="24" :md="8">
            <el-form-item label="流程名称" required>
              <el-input v-model="form.name" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :md="8">
            <el-form-item label="适用合同类型" required>
              <el-select v-model="form.contract_type" placeholder="请选择" style="width: 100%" :disabled="flowSource === 'external'">
                <el-option v-for="t in typeOptions" :key="t.value" :label="t.label" :value="t.value" />
              </el-select>
              <div class="tool-hint" v-if="flowSource === 'external'">
                按来源匹配，不区分类型 <HintTip content="外部合同审批流程按「合同来源 = 外部登记」匹配；停用后外部合同回退到对应类型 / default 流程。" />
              </div>
              <div class="tool-hint" v-else>default 为兜底流程；同一类型只能有一个流程</div>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :md="8">
            <el-form-item label="状态">
              <el-switch v-model="form.is_active" active-text="启用" inactive-text="停用" />
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="说明">
              <el-input v-model="form.description" type="textarea" :rows="2" />
            </el-form-item>
          </el-col>
        </el-row>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Share /></el-icon>审批节点</span>
        <el-button v-if="canManageFlows" type="primary" size="small" @click="addNode"><el-icon><Plus /></el-icon>添加节点</el-button>
      </div>
      <div class="panel-body">
        <div v-if="!nodes.length" class="empty-state">
          <el-icon><Share /></el-icon>还没有审批节点，点击右上角「添加节点」
        </div>

        <div class="node-list">
          <div v-for="(node, index) in nodes" :key="index" class="node-row">
            <div class="node-rail">
              <div class="node-index">{{ index + 1 }}</div>
              <div v-if="index < nodes.length - 1" class="node-line"></div>
            </div>

            <div class="node-card">
              <el-row :gutter="12">
                <el-col :xs="24" :md="8">
                  <el-form-item label="节点名称">
                    <el-input v-model="node.node_name" placeholder="例如：法务审核" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="6">
                  <el-form-item label="审批人来源">
                    <el-select v-model="node.approver_type">
                      <el-option label="按角色" value="role" />
                      <el-option label="按部门负责人" value="department_manager" />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col v-if="node.approver_type === 'role'" :xs="24" :md="6">
                  <el-form-item label="角色">
                    <el-select v-model="node.approver_role">
                      <el-option
                        v-for="role in options.roles"
                        :key="role.value"
                        :label="role.label"
                        :value="role.value"
                      />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col v-else :xs="24" :md="6">
                  <el-form-item label="部门">
                    <el-select v-model="node.department_id" clearable placeholder="合同所属部门">
                      <el-option
                        v-for="dept in options.departments"
                        :key="dept.id"
                        :label="dept.name"
                        :value="dept.id"
                      />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="4">
                  <div class="node-actions">
                    <el-button circle size="small" :disabled="index === 0" @click="move(index, -1)">
                      <el-icon><Top /></el-icon>
                    </el-button>
                    <el-button circle size="small" :disabled="index === nodes.length - 1" @click="move(index, 1)">
                      <el-icon><Bottom /></el-icon>
                    </el-button>
                    <el-button circle size="small" type="danger" plain @click="removeNode(index)">
                      <el-icon><Delete /></el-icon>
                    </el-button>
                  </div>
                </el-col>
              </el-row>
              <el-row :gutter="12" style="margin-top: 4px">
                <el-col :xs="24" :md="8">
                  <el-form-item label="签署方式">
                    <el-select v-model="node.sign_mode">
                      <el-option v-for="m in options.sign_modes || []" :key="m.value" :label="m.label" :value="m.value" />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :md="16">
                  <el-form-item label="通过条件（可选，不满足则跳过本节点）">
                    <el-input-group>
                      <el-select v-model="node.condition_field" clearable placeholder="不设条件" style="width: 130px">
                        <el-option v-for="f in options.condition_fields || []" :key="f.value" :label="f.label" :value="f.value" />
                      </el-select>
                      <el-select v-if="node.condition_field" v-model="node.condition_op" style="width: 110px">
                        <el-option v-for="o in options.condition_ops || []" :key="o.value" :label="o.label" :value="o.value" />
                      </el-select>
                      <el-input v-if="node.condition_field" v-model="node.condition_value" placeholder="比较值" />
                    </el-input-group>
                  </el-form-item>
                </el-col>
              </el-row>
              <div class="tool-hint">
                指派与签署规则 <HintTip :content="(node.approver_type === 'role'
                  ? `按「${roleLabels[node.approver_role] || node.approver_role}」角色匹配审批人，优先合同所属部门同角色用户。`
                  : '取所选部门负责人；未选部门时使用合同自身所属部门的负责人。')
                  + (node.sign_mode === 'or' ? ' 或签：任一人通过即进入下一节点。'
                  : node.sign_mode === 'and' ? ' 会签：需全部审批人通过，任一人退回则流程退回。' : '')" />
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div v-if="preview" class="panel" style="margin-top: 14px">
      <div class="panel-head">
        <span class="panel-title"><el-icon><View /></el-icon>审批人预览</span>
        <div class="preview-controls">
          <el-select v-model="previewDepartment" clearable placeholder="模拟合同所属部门" style="width: 200px" @change="previewFlow">
            <el-option v-for="dept in options.departments" :key="dept.id" :label="dept.name" :value="dept.id" />
          </el-select>
          <span class="tool-hint">按当前用户与部门配置预演实际指派结果</span>
        </div>
      </div>
      <div class="panel-body">
        <el-alert
          v-for="(warning, index) in preview.warnings"
          :key="index"
          type="warning"
          :closable="false"
          show-icon
          :title="warning"
          style="margin-bottom: 8px"
        />
        <div v-if="!preview.items.length" class="empty-state">没有可预览的审批节点</div>
        <div v-else class="preview-list">
          <div v-for="item in preview.items" :key="item.order" class="preview-row">
            <span class="preview-order">{{ item.order }}</span>
            <span class="preview-node">{{ item.node_name }}</span>
            <span class="preview-source">{{ item.source }}</span>
            <span v-if="item.user" class="preview-user">
              <el-avatar :size="24">{{ (item.user.display_name || "?").slice(0, 1) }}</el-avatar>
              {{ item.user.display_name }}
              <el-tag v-if="item.fallback" size="small" type="warning" effect="light">兜底</el-tag>
            </span>
            <span v-else class="preview-user preview-missing"><el-icon><Warning /></el-icon>无可用审批人</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.node-list { display: flex; flex-direction: column; }
.node-row { display: flex; gap: 14px; }
.node-rail { flex: 0 0 36px; display: flex; flex-direction: column; align-items: center; }
.node-index {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  background: linear-gradient(140deg, #6366f1, #4338ca);
  color: #fff;
  font-weight: 700;
  font-size: 13px;
  display: grid;
  place-items: center;
  box-shadow: 0 0 0 4px rgba(79, 70, 229, 0.12);
}
.node-line { flex: 1; width: 2px; margin: 6px 0; background: linear-gradient(#c7d2fe, #eef1f7); }
.node-card {
  flex: 1;
  min-width: 0;
  padding: 14px 16px 10px;
  border: 1px solid var(--app-line);
  border-radius: 12px;
  background: #fff;
  margin-bottom: 12px;
}
.node-card:hover { border-color: #c7d2fe; }
.node-card :deep(.el-form-item) { margin-bottom: 10px; }
.node-actions { display: flex; gap: 4px; padding-top: 26px; }
.preview-controls { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.preview-list { display: flex; flex-direction: column; }
.preview-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 4px;
  border-bottom: 1px solid var(--app-line);
  flex-wrap: wrap;
}
.preview-row:last-child { border-bottom: none; }
.preview-order {
  flex: 0 0 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--app-primary-soft, #eef2ff);
  color: var(--app-primary, #4f46e5);
  font-weight: 700;
  font-size: 12px;
  display: grid;
  place-items: center;
}
.preview-node { font-weight: 600; min-width: 110px; }
.preview-source { color: var(--app-muted, #6b7280); font-size: 13px; flex: 1; min-width: 130px; }
.preview-user { display: inline-flex; align-items: center; gap: 6px; }
.preview-missing { color: var(--app-danger, #dc2626); }
@media (max-width: 640px) {
  .preview-controls { width: 100%; }
  .preview-row { gap: 8px; }
}
</style>
