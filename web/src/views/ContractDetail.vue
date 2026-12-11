<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, download, session } from "../api";

const route = useRoute();
const router = useRouter();
const loading = ref(false);
const detail = ref(null);
const activeTab = ref("overview");

const uploadOpen = ref(false);
const managerOpen = ref(false);
const signOpen = ref(false);
const terminateOpen = ref(false);
const busy = ref(false);

const uploadForm = reactive({ file_category: "attachment", file_type: "main", remark: "" });
const uploadFile = ref(null);
const managerForm = reactive({ username: "" });
const signForm = reactive({ signed_date: "", signer: "" });
const terminateForm = reactive({ reason: "" });

const contractId = computed(() => Number(route.params.id));
const contract = computed(() => detail.value?.contract || {});
const permissions = computed(() => detail.value?.permissions || {});
const nodes = computed(() => detail.value?.nodes || []);
const files = computed(() => detail.value?.files || []);
const managers = computed(() => detail.value?.managers || []);
const logs = computed(() => detail.value?.logs || []);
const instance = computed(() => detail.value?.instance || null);
const notifyRecipients = computed(() => detail.value?.notify_recipients || []);

const statusMap = computed(() =>
  Object.fromEntries((session.meta?.statuses || []).map((item) => [item.value, item.label]))
);
const statusTag = {
  draft: "info",
  approving: "warning",
  approved: "primary",
  signed: "success",
  archived: "info",
  terminated: "danger",
};

const categoryLabel = { draft: "正文草稿", attachment: "普通附件", sealed_scan: "已盖章扫描件" };
const resultLabel = { pending: "待处理", approved: "已通过", rejected: "已退回", transferred: "已转交" };
const resultTag = { approved: "success", rejected: "danger", transferred: "info", pending: "warning" };

const sealedCount = computed(() => files.value.filter((f) => f.file_category === "sealed_scan").length);

const sealedFiles = computed(() => files.value.filter((f) => f.file_category === "sealed_scan"));

async function load() {
  loading.value = true;
  try {
    const response = await api.get(`/contracts/${contractId.value}`);
    detail.value = response.data;
    signForm.signed_date = response.data.contract.signed_date || "";
    signForm.signer = response.data.contract.signer || session.user?.display_name || "";
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function runAction(path, payload, successMessage) {
  busy.value = true;
  try {
    const response = await api.post(path, payload);
    ElMessage.success(response.message || successMessage);
    await load();
    return true;
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
    return false;
  } finally {
    busy.value = false;
  }
}

async function submitApproval() {
  try {
    await ElMessageBox.confirm(
      "提交后将按合同类型进入审批流程，期间不能修改主要信息。确定提交？",
      "提交审批",
      { confirmButtonText: "提交", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  await runAction(`/contracts/${contractId.value}/submit`, {}, "已提交审批。");
}

async function archive() {
  try {
    await ElMessageBox.confirm("归档后合同进入只读状态，文件与审批记录仍可查看。确定归档？", "归档合同", {
      confirmButtonText: "归档",
      cancelButtonText: "取消",
      type: "warning",
    });
  } catch (error) {
    return;
  }
  await runAction(`/contracts/${contractId.value}/archive`, {}, "合同已归档。");
}

async function doSign() {
  const ok = await runAction(`/contracts/${contractId.value}/sign`, { ...signForm }, "合同已标记为已签署。");
  if (ok) signOpen.value = false;
}

async function doTerminate() {
  const ok = await runAction(`/contracts/${contractId.value}/terminate`, { ...terminateForm }, "合同已终止。");
  if (ok) {
    terminateOpen.value = false;
    terminateForm.reason = "";
  }
}

async function addManager() {
  if (!managerForm.username) {
    ElMessage.warning("请选择用户");
    return;
  }
  const ok = await runAction(`/contracts/${contractId.value}/managers`, { username: managerForm.username }, "已授权。");
  if (ok) {
    managerOpen.value = false;
    managerForm.username = "";
  }
}

async function removeManager(row) {
  try {
    await ElMessageBox.confirm(
      `移除后 ${row.display_name} 将失去对这份合同的管理权限。确定移除？`,
      "移除管理人",
      { confirmButtonText: "移除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  try {
    const response = await api.del(`/contracts/${contractId.value}/managers/${row.user_id}`);
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function onPickFile(file) {
  uploadFile.value = file.raw || null;
  return false;
}

async function doUpload() {
  if (!uploadFile.value) {
    ElMessage.warning("请选择要上传的文件");
    return;
  }
  busy.value = true;
  try {
    const payload = new FormData();
    payload.append("file", uploadFile.value);
    payload.append("file_category", uploadForm.file_category);
    if (uploadForm.file_category === "sealed_scan") payload.append("file_type", uploadForm.file_type);
    if (uploadForm.remark) payload.append("remark", uploadForm.remark);
    const response = await api.upload(`/contracts/${contractId.value}/files`, payload);
    ElMessage.success(response.message || "文件已上传。");
    uploadOpen.value = false;
    uploadFile.value = null;
    uploadForm.remark = "";
    await load();
    activeTab.value = "files";
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    busy.value = false;
  }
}

async function setCurrent(row) {
  try {
    const response = await api.post(`/contracts/${contractId.value}/files/${row.id}/set-current`, {});
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function deleteFile(row) {
  try {
    await ElMessageBox.confirm(
      `删除后「${row.original_name}」将从列表中隐藏（文件本身仍保留在存储中）。`,
      "删除文件",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch (error) {
    return;
  }
  try {
    const response = await api.del(`/contracts/${contractId.value}/files/${row.id}`);
    ElMessage.success(response.message);
    await load();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function downloadFile(row) {
  download(`/contracts/${contractId.value}/files/${row.id}`, row.original_name);
}

function nodeState(node) {
  const isCurrent =
    instance.value &&
    instance.value.status === "pending" &&
    node.result === "pending" &&
    node.node_order === instance.value.current_node_order;
  if (isCurrent) return { type: "primary", icon: "Loading", label: "审批中" };
  if (node.result === "approved") return { type: "success", icon: "CircleCheck", label: "已通过" };
  if (node.result === "rejected") return { type: "danger", icon: "CircleClose", label: "已退回" };
  if (node.result === "transferred") return { type: "info", icon: "Switch", label: "已转交" };
  return { type: "info", icon: "Clock", label: "待处理" };
}

onMounted(load);
</script>

<template>
  <div v-loading="loading">
    <div v-if="detail" class="detail-hero">
      <div style="min-width: 0; flex: 1 1 380px">
        <div class="detail-eyebrow">
          <span class="mono">{{ contract.contract_no }}</span>
          <span>·</span>
          <span>{{ detail.type_label }}</span>
          <el-tag v-if="contract.source === 'external'" type="warning" size="small" effect="plain">外部登记</el-tag>
          <el-tag v-if="contract.group_name" type="info" size="small" effect="plain">{{ contract.group_name }}</el-tag>
        </div>
        <h1>{{ contract.title }}</h1>
        <div class="detail-chips">
          <el-tag :type="statusTag[contract.status] || 'info'" effect="dark">
            {{ statusMap[contract.status] || contract.status }}
          </el-tag>
          <span class="meta-chip"><el-icon><OfficeBuilding /></el-icon>{{ contract.counterparty }}</span>
          <span class="meta-chip">
            <el-icon><Money /></el-icon>
            {{ contract.amount != null ? Number(contract.amount).toFixed(2) + " " + contract.currency : "未填写金额" }}
          </span>
          <span class="meta-chip"><el-icon><Calendar /></el-icon>{{ contract.start_date || "—" }} 至 {{ contract.end_date || "—" }}</span>
          <span v-if="detail.days_left != null && detail.days_left < 0" class="meta-chip is-danger">
            <el-icon><WarningFilled /></el-icon>已逾期 {{ -detail.days_left }} 天
          </span>
          <span v-else-if="detail.days_left != null && detail.days_left <= 30" class="meta-chip is-warning">
            <el-icon><AlarmClock /></el-icon>剩余 {{ detail.days_left }} 天
          </span>
        </div>
      </div>

      <div class="page-actions">
        <el-button
          v-if="permissions.can_submit"
          type="primary"
          :loading="busy"
          @click="submitApproval"
        >
          <el-icon><Promotion /></el-icon>提交审批
        </el-button>
        <el-button
          v-if="permissions.can_sign"
          type="primary"
          :disabled="!detail.has_sealed"
          :title="detail.has_sealed ? '' : '请先上传当前有效的已盖章扫描件'"
          @click="signOpen = true"
        >
          <el-icon><EditPen /></el-icon>标记已签署
        </el-button>
        <el-button v-if="permissions.can_archive" type="info" @click="archive">
          <el-icon><Box /></el-icon>归档
        </el-button>

        <el-dropdown trigger="click">
          <el-button>更多操作<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item v-if="permissions.can_edit" @click="router.push(`/contracts/${contractId}/edit`)">
                <el-icon><EditPen /></el-icon>编辑合同信息
              </el-dropdown-item>
              <el-dropdown-item v-if="permissions.can_write_files" @click="uploadOpen = true">
                <el-icon><Upload /></el-icon>上传合同文件
              </el-dropdown-item>
              <el-dropdown-item v-if="permissions.can_grant" @click="managerOpen = true">
                <el-icon><UserFilled /></el-icon>添加合同管理人
              </el-dropdown-item>
              <el-dropdown-item divided v-if="permissions.can_terminate" @click="terminateOpen = true">
                <span style="color: #be123c"><el-icon><CircleClose /></el-icon>终止合同</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <div v-if="detail" class="panel">
      <el-tabs v-model="activeTab" class="detail-tabs">
        <el-tab-pane name="overview">
          <template #label><span class="tab-label"><el-icon><Document /></el-icon>概览</span></template>
          <div class="panel-body">
            <el-row :gutter="18">
              <el-col :xs="24" :lg="15">
                <div class="section-title">基本信息</div>
                <el-descriptions :column="2" border size="small">
                  <el-descriptions-item label="来源">
                    {{ contract.source === "external" ? "外部登记" : "系统内创建" }}
                  </el-descriptions-item>
                  <el-descriptions-item label="分组">{{ contract.group_name || "-" }}</el-descriptions-item>
                  <el-descriptions-item label="负责人">{{ detail.owner_name || contract.owner_id }}</el-descriptions-item>
                  <el-descriptions-item label="部门">{{ contract.department || "-" }}</el-descriptions-item>
                  <el-descriptions-item label="签署日期">{{ contract.signed_date || "-" }}</el-descriptions-item>
                  <el-descriptions-item label="签署人">{{ contract.signer || "-" }}</el-descriptions-item>
                  <el-descriptions-item label="纸质原件位置" :span="2">
                    {{ contract.original_location || "-" }}
                  </el-descriptions-item>
                  <el-descriptions-item label="创建时间">{{ contract.created_at }}</el-descriptions-item>
                  <el-descriptions-item label="最近更新">{{ contract.updated_at }}</el-descriptions-item>
                  <el-descriptions-item v-if="contract.remark" label="备注" :span="2">
                    {{ contract.remark }}
                  </el-descriptions-item>
                </el-descriptions>
              </el-col>

              <el-col :xs="24" :lg="9">
                <div class="section-title">
                  合同管理人
                  <el-button v-if="permissions.can_grant" link type="primary" @click="managerOpen = true">
                    <el-icon><Plus /></el-icon>添加
                  </el-button>
                </div>
                <el-table :data="managers" size="small" empty-text="暂无其他管理人">
                  <el-table-column label="姓名" min-width="110">
                    <template #default="{ row }">
                      <strong>{{ row.display_name }}</strong>
                      <div class="tool-hint mono">{{ row.username }}</div>
                    </template>
                  </el-table-column>
                  <el-table-column prop="department" label="部门" width="100">
                    <template #default="{ row }">{{ row.department || "-" }}</template>
                  </el-table-column>
                  <el-table-column label="操作" width="70" align="right">
                    <template #default="{ row }">
                      <el-button v-if="permissions.can_grant" link type="danger" @click="removeManager(row)">移除</el-button>
                      <span v-else class="tool-hint">-</span>
                    </template>
                  </el-table-column>
                </el-table>
                <div class="tool-hint" style="margin-top: 8px">发起人及 admin / legal 始终拥有管理权限。</div>
              </el-col>
            </el-row>
          </div>
        </el-tab-pane>

        <el-tab-pane name="files">
          <template #label>
            <span class="tab-label"><el-icon><Paperclip /></el-icon>文件<el-badge :value="files.length" type="info" class="tab-badge" /></span>
          </template>
          <div class="panel-head">
            <span class="panel-title">
              <el-icon><Paperclip /></el-icon>合同文件与盖章件
              <span class="tool-hint">{{ files.length }} 个文件 · 盖章件 {{ sealedCount }}</span>
            </span>
            <el-button v-if="permissions.can_write_files" type="primary" size="small" @click="uploadOpen = true">
              <el-icon><Upload /></el-icon>上传文件
            </el-button>
            <span v-else class="tool-hint">合同已归档或终止，文件为只读</span>
          </div>
          <el-table :data="files" size="small" empty-text="还没有上传任何文件">
            <el-table-column label="文件名" min-width="200">
              <template #default="{ row }">
                <strong>{{ row.original_name }}</strong>
                <div v-if="row.remark" class="tool-hint">{{ row.remark }}</div>
              </template>
            </el-table-column>
            <el-table-column label="分类" width="120">
              <template #default="{ row }">
                <el-tag size="small" effect="plain" type="info">{{ categoryLabel[row.file_category] || row.file_category }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="类型" width="100">
              <template #default="{ row }">{{ row.file_type || "-" }}</template>
            </el-table-column>
            <el-table-column label="版本" width="70">
              <template #default="{ row }"><span class="num-strong">v{{ row.version_no }}</span></template>
            </el-table-column>
            <el-table-column label="状态" width="80">
              <template #default="{ row }">
                <el-tag v-if="row.is_current" type="success" size="small">当前</el-tag>
                <span v-else class="tool-hint">历史</span>
              </template>
            </el-table-column>
            <el-table-column prop="uploader_name" label="上传人" width="100" />
            <el-table-column prop="uploaded_at" label="上传时间" width="160" />
            <el-table-column label="操作" width="190" align="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="downloadFile(row)">下载</el-button>
                <el-button
                  v-if="row.file_category === 'sealed_scan' && !row.is_current && permissions.editable"
                  link
                  type="primary"
                  @click="setCurrent(row)"
                >设为当前</el-button>
                <el-button
                  v-if="permissions.editable && (session.user.role === 'admin' || row.uploaded_by === session.user.id)"
                  link
                  type="danger"
                  @click="deleteFile(row)"
                >删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane name="approval">
          <template #label>
            <span class="tab-label"><el-icon><Stamp /></el-icon>审批<el-badge :value="nodes.length" type="info" class="tab-badge" /></span>
          </template>
          <div class="panel-body">
            <el-row :gutter="18">
              <el-col :xs="24" :lg="10">
                <div class="section-title">
                  流程进度
                  <el-tag v-if="instance" size="small" :type="instance.status === 'pending' ? 'warning' : instance.status === 'approved' ? 'success' : 'danger'">
                    {{ instance.status === "pending" ? `进行中 · 第 ${instance.current_node_order} 节点` : instance.status === "approved" ? "全部通过" : "已退回" }}
                  </el-tag>
                </div>
                <el-timeline v-if="nodes.length">
                  <el-timeline-item
                    v-for="node in nodes"
                    :key="node.id"
                    :type="nodeState(node).type"
                    :hollow="nodeState(node).label === '待处理'"
                    :timestamp="node.acted_at || ''"
                  >
                    <div class="node-name">
                      {{ node.node_name }}
                      <el-tag size="small" effect="plain" :type="nodeState(node).type">{{ nodeState(node).label }}</el-tag>
                    </div>
                    <div class="tool-hint">审批人：{{ node.approver_name || "-" }}</div>
                    <div v-if="node.comment" class="node-comment">{{ node.comment }}</div>
                  </el-timeline-item>
                </el-timeline>
                <el-empty v-else description="尚未提交审批，暂无流程进度" :image-size="80" />
                <div v-if="instance && instance.status === 'approved'" class="notify-summary">
                  <div class="section-title">审批完成通知</div>
                  <div v-if="notifyRecipients.length" class="notify-chips">
                    <el-tag v-for="person in notifyRecipients" :key="person.id" size="small" effect="plain" type="primary">
                      <el-icon><Bell /></el-icon>{{ person.display_name }}
                    </el-tag>
                  </div>
                  <div v-else class="tool-hint">未指定站内通知人员</div>
                  <div v-if="instance.notify_emails" class="tool-hint">外部邮箱：{{ instance.notify_emails }}</div>
                  <div v-if="instance.notify_message" class="node-comment">附言：{{ instance.notify_message }}</div>
                </div>
              </el-col>
              <el-col :xs="24" :lg="14">
                <div class="section-title">审批记录</div>
                <el-table :data="nodes" size="small" empty-text="尚未提交审批">
                  <el-table-column prop="node_order" label="#" width="50" />
                  <el-table-column prop="node_name" label="节点" min-width="110" />
                  <el-table-column prop="approver_name" label="审批人" width="100" />
                  <el-table-column label="结果" width="90">
                    <template #default="{ row }">
                      <el-tag size="small" :type="resultTag[row.result] || 'info'">{{ resultLabel[row.result] || row.result }}</el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column prop="comment" label="意见" min-width="120" show-overflow-tooltip>
                    <template #default="{ row }">{{ row.comment || "-" }}</template>
                  </el-table-column>
                  <el-table-column prop="acted_at" label="时间" width="150">
                    <template #default="{ row }">{{ row.acted_at || "-" }}</template>
                  </el-table-column>
                </el-table>
              </el-col>
            </el-row>
          </div>
        </el-tab-pane>

        <el-tab-pane name="logs">
          <template #label>
            <span class="tab-label"><el-icon><Clock /></el-icon>日志<el-badge :value="logs.length" type="info" class="tab-badge" /></span>
          </template>
          <el-table :data="logs" size="small" empty-text="暂无日志">
            <el-table-column prop="created_at" label="时间" width="170" />
            <el-table-column prop="operator_name" label="操作人" width="110">
              <template #default="{ row }">{{ row.operator_name || "系统" }}</template>
            </el-table-column>
            <el-table-column label="动作" width="120">
              <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.action }}</el-tag></template>
            </el-table-column>
            <el-table-column prop="detail" label="详情" min-width="260" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- 上传文件 -->
    <el-dialog v-model="uploadOpen" title="上传合同文件" width="520px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="文件分类">
              <el-select v-model="uploadForm.file_category">
                <el-option label="普通附件" value="attachment" />
                <el-option label="正文草稿" value="draft" />
                <el-option label="已盖章扫描件" value="sealed_scan" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col v-if="uploadForm.file_category === 'sealed_scan'" :span="12">
            <el-form-item label="盖章件子类型">
              <el-select v-model="uploadForm.file_type">
                <el-option label="main（主合同）" value="main" />
                <el-option label="annex（盖章页）" value="annex" />
                <el-option label="supplement（补充协议）" value="supplement" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="选择文件">
          <el-upload :auto-upload="false" :limit="1" accept=".pdf,.jpg,.jpeg,.png" :on-change="onPickFile">
            <el-button><el-icon><FolderOpened /></el-icon>选择文件</el-button>
            <template #tip><div class="tool-hint">支持 PDF / JPG / PNG，单文件 ≤ 20MB；同名文件自动递增版本号。</div></template>
          </el-upload>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="uploadForm.remark" placeholder="可选，便于日后检索" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="uploadOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="doUpload">上传</el-button>
      </template>
    </el-dialog>

    <!-- 添加管理人 -->
    <el-dialog v-model="managerOpen" title="添加合同管理人" width="480px">
      <p class="tool-hint" style="margin-top: 0">被授权的用户可以编辑这份合同、上传文件并提交审批。</p>
      <el-form label-position="top">
        <el-form-item label="选择用户">
          <el-select v-model="managerForm.username" filterable placeholder="搜索姓名或用户名" style="width: 100%">
            <el-option
              v-for="user in detail?.users || []"
              :key="user.username"
              :label="`${user.display_name}（${user.username}）· ${user.department || '未设部门'}`"
              :value="user.username"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="managerOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="addManager">确认授权</el-button>
      </template>
    </el-dialog>

    <!-- 标记签署 -->
    <el-dialog v-model="signOpen" title="标记为已签署" width="460px">
      <el-form label-position="top">
        <el-row :gutter="14">
          <el-col :span="12">
            <el-form-item label="签署日期">
              <el-date-picker v-model="signForm.signed_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="签署人">
              <el-input v-model="signForm.signer" />
            </el-form-item>
          </el-col>
        </el-row>
        <div class="tool-hint">当前盖章件：{{ sealedFiles.find((f) => f.is_current)?.original_name || "未上传" }}</div>
      </el-form>
      <template #footer>
        <el-button @click="signOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="doSign">确认签署</el-button>
      </template>
    </el-dialog>

    <!-- 终止 -->
    <el-dialog v-model="terminateOpen" title="终止合同" width="460px">
      <el-alert type="error" :closable="false" show-icon title="终止后合同进入只读状态，且无法恢复。" style="margin-bottom: 14px" />
      <el-form label-position="top">
        <el-form-item label="终止原因">
          <el-input v-model="terminateForm.reason" placeholder="请简要说明终止原因，将记录在日志中" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="terminateOpen = false">取消</el-button>
        <el-button type="danger" :loading="busy" @click="doTerminate">确认终止</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.detail-tabs :deep(.el-tabs__header) { margin: 0; padding: 0 16px; border-bottom: 1px solid var(--app-line-soft); }
.detail-tabs :deep(.el-tabs__nav-wrap::after) { display: none; }
.tab-label { display: inline-flex; align-items: center; gap: 5px; }
.tab-badge { margin-left: 6px; }
.tab-badge :deep(.el-badge__content) { font-size: 10px; height: 16px; line-height: 16px; padding: 0 5px; }
.section-title {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  font-weight: 750;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #94a3b8;
  margin: 0 0 12px;
}
.node-name { font-weight: 650; display: flex; align-items: center; gap: 8px; }
.node-comment {
  margin-top: 6px;
  padding: 8px 10px;
  border-left: 3px solid var(--app-line);
  background: #f8f9fc;
  border-radius: 0 8px 8px 0;
  font-size: 13px;
}
.notify-summary { margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--app-line); }
.notify-chips { display: flex; flex-wrap: wrap; gap: 6px; }
</style>
