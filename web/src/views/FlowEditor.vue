<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api } from "../api";

const route = useRoute();
const router = useRouter();
const loading = ref(false);
const saving = ref(false);
const flowId = computed(() => Number(route.params.id));

const form = reactive({ name: "", contract_type: "", description: "", is_active: true });
const nodes = ref([]);
const options = reactive({ contract_types: [], departments: [], roles: [] });

const roleLabels = {
  admin: "管理员",
  legal: "法务",
  business: "业务发起人",
  approver: "审批人",
  viewer: "只读",
};

async function load() {
  loading.value = true;
  try {
    const [flowResponse, listResponse] = await Promise.all([
      api.get(`/flows/${flowId.value}`),
      api.get("/flows"),
    ]);
    const flow = flowResponse.data.flow;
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

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div class="page-heading">
      <div>
        <h1 class="page-title">流程设计</h1>
        <div class="page-subtitle">节点按顺序依次审批；审批人来源支持「按角色」或「按部门负责人」自动解析</div>
      </div>
      <div class="page-actions">
        <el-button @click="router.push('/admin/flows')"><el-icon><Back /></el-icon>返回列表</el-button>
        <el-button type="primary" :loading="saving" @click="save"><el-icon><Check /></el-icon>保存流程</el-button>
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
              <el-input v-model="form.contract_type" disabled />
              <div class="tool-hint">合同类型创建后不可修改，如需调整请新建流程</div>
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
        <el-button type="primary" size="small" @click="addNode"><el-icon><Plus /></el-icon>添加节点</el-button>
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
              <div class="tool-hint">
                <template v-if="node.approver_type === 'role'">
                  按「{{ roleLabels[node.approver_role] || node.approver_role }}」角色匹配第一位启用用户；优先合同所属部门的同角色用户。
                </template>
                <template v-else>
                  取所选部门的负责人；未选择部门时使用合同自身所属部门的负责人。
                </template>
              </div>
            </div>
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
</style>
