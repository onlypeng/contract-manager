<script setup>
import { firstFieldError } from "../validators";
import { computed, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, refreshUnread } from "../api";
import { usePermissions } from "../permissions";
import { TODO_LABEL, TODO_UNIT, todoBadge, todoEmpty } from "../noticeText";
import { useTableLoader } from "../asyncTable";
import DataTable from "../components/DataTable.vue";

const router = useRouter();
const data = ref({ todos: [], done: [], users: [] });
const dialogOpen = ref(false);
const busy = ref(false);
const mode = ref("approve");
const current = ref(null);
const form = reactive({
  comment: "",
  to_username: "",
  notify_user_ids: [],
  notify_emails: [],
  notify_message: "",
});

const todos = computed(() => data.value.todos || []);
const done = computed(() => data.value.done || []);
const { can } = usePermissions();

// Batch approval selection
const selectedIds = ref([]);
const batchOpen = ref(false);
const batchBusy = ref(false);
const batchComment = ref("");
const batchResult = ref(null);
const allSelected = computed(
  () => todos.value.length > 0 && todos.value.every((node) => selectedIds.value.includes(node.id))
);
const someSelected = computed(
  () => selectedIds.value.length > 0 && !allSelected.value
);

function toggleOne(id, checked) {
  if (checked) {
    if (!selectedIds.value.includes(id)) selectedIds.value = [...selectedIds.value, id];
  } else {
    selectedIds.value = selectedIds.value.filter((item) => item !== id);
  }
}

function toggleAll(checked) {
  selectedIds.value = checked ? todos.value.map((node) => node.id) : [];
}

function openBatch() {
  if (!selectedIds.value.length) {
    ElMessage.warning("请先勾选要批量通过的待办。");
    return;
  }
  batchComment.value = "";
  batchResult.value = null;
  batchOpen.value = true;
}

async function submitBatch() {
  const fieldError = firstFieldError({ comment: batchComment.value }, { comment: "批量审批意见" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  batchBusy.value = true;
  const titleById = new Map(todos.value.map((node) => [node.id, node.title]));
  try {
    const response = await api.post("/approvals/batch-approve", {
      node_ids: selectedIds.value,
      comment: batchComment.value,
    });
    const result = response.data;
    batchResult.value = {
      ...result,
      items: (result.items || []).map((item) => ({
        ...item,
        title: titleById.get(item.node_id) || "",
      })),
    };
    ElMessage.success(response.message);
    selectedIds.value = [];
    refresh();
    refreshUnread();
    if (!result.failed) batchOpen.value = false;
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    batchBusy.value = false;
  }
}

const modeMeta = {
  approve: { title: "通过审批", button: "确认通过", type: "success" },
  reject: { title: "退回合同", button: "确认退回", type: "danger" },
  transfer: { title: "转交审批", button: "确认转交", type: "primary" },
};

const resultTag = { approved: "success", rejected: "danger", transferred: "info" };
const resultLabel = { approved: "已通过", rejected: "已退回", transferred: "已转交" };

const { loading, refreshing, reload, refresh } = useTableLoader(async (isStale) => {
  const response = await api.get("/approvals");
  if (isStale()) return;
  data.value = response.data;
});

function open(node, action) {
  mode.value = action;
  current.value = node;
  form.comment = "";
  form.to_username = "";
  form.notify_user_ids = [...(node.notify_user_ids || [])];
  form.notify_emails = [...(node.notify_emails || [])];
  form.notify_message = node.notify_message || "";
  dialogOpen.value = true;
}

async function submit() {
  const fieldError = firstFieldError(form, { comment: "意见" });
  if (fieldError) { ElMessage.warning(fieldError); return; }
  if (!current.value) return;
  if (mode.value === "reject" && !form.comment.trim()) {
    ElMessage.warning("退回时必须填写原因");
    return;
  }
  if (mode.value === "transfer" && !form.to_username) {
    ElMessage.warning("请选择转交接收人");
    return;
  }
  busy.value = true;
  try {
    const path = `/approvals/${current.value.id}/${mode.value}`;
    const payload = { comment: form.comment };
    if (mode.value === "transfer") payload.to_username = form.to_username;
    if (mode.value === "approve") {
      payload.notify_user_ids = form.notify_user_ids;
      payload.notify_emails = form.notify_emails;
      payload.notify_message = form.notify_message;
    }
    const response = await api.post(path, payload);
    ElMessage.success(response.message);
    dialogOpen.value = false;
    // The current user's own todo is cleared by this action; refresh the
    // shared badge immediately instead of waiting for the header poll.
    refresh();
    refreshUnread();
  } catch (error) {
    ElMessage.error(error.errors?.join("；") || error.message);
  } finally {
    busy.value = false;
  }
}

</script>

<template>
  <div>
    <div class="page-heading">
      <div class="page-heading-main">
        <div class="page-heading-title">待办审批</div>
        <div class="page-heading-sub">按流程节点处理待审批合同，已审批记录可随时回看</div>
      </div>
      <div class="page-actions">
        <el-button :loading="refreshing" @click="refresh"><el-icon><Refresh /></el-icon>刷新</el-button>
        <el-tag v-if="todos.length" type="warning" effect="dark">{{ todoBadge(todos.length) }}</el-tag>
      </div>
    </div>

    <div v-if="todos.length" v-loading="loading">
      <div class="todo-toolbar">
        <el-checkbox
          :model-value="allSelected"
          :indeterminate="someSelected"
          @change="toggleAll"
        >
          全选（已选 {{ selectedIds.length }} / {{ todos.length }}）
        </el-checkbox>
        <el-button v-if="can('approval:act')" type="success" size="small" :disabled="!selectedIds.length" @click="openBatch">
          <el-icon><Select /></el-icon> 批量通过
        </el-button>
      </div>
      <div
        v-for="node in todos"
        :key="node.id"
        class="todo-card"
        :class="{ 'is-selected': selectedIds.includes(node.id) }"
      >
        <div class="todo-head">
          <div class="todo-main">
            <el-checkbox
              :model-value="selectedIds.includes(node.id)"
              class="todo-check"
              @change="(checked) => toggleOne(node.id, checked)"
            />
            <div style="min-width: 0">
              <p class="todo-title">{{ node.title }}</p>
              <div class="todo-meta">
                <span class="mono">{{ node.contract_no }}</span> · {{ node.counterparty }}
              </div>
              <div style="margin-top: 8px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
                <span class="node-chip"><el-icon><Position /></el-icon>节点 {{ node.node_order }}：{{ node.node_name }}</span>
                <span class="tool-hint">发起于 {{ node.instance_created }}</span>
              </div>
            </div>
          </div>
          <div class="page-actions">
            <el-button @click="router.push(`/contracts/${node.contract_id}`)">
              <el-icon><View /></el-icon>查看合同
            </el-button>
            <template v-if="can('approval:act')">
              <el-button type="success" @click="open(node, 'approve')">
                <el-icon><Check /></el-icon>通过
              </el-button>
              <el-button type="danger" plain @click="open(node, 'reject')">
                <el-icon><Close /></el-icon>退回
              </el-button>
              <el-button plain @click="open(node, 'transfer')">
                <el-icon><Switch /></el-icon>转交
              </el-button>
            </template>
          </div>
        </div>
      </div>
    </div>

    <div v-else class="panel" style="margin-bottom: 14px">
      <div class="empty-state"><el-icon><CircleCheck /></el-icon>{{ todoEmpty }}，处理完毕</div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title"><el-icon><Clock /></el-icon>我已审批</span>
        <span class="tool-hint">最近 100 条</span>
      </div>
      <DataTable :data="done" :loading="loading" size="small" empty-text="暂无已审批记录">
        <el-table-column prop="contract_no" label="合同编号" width="160">
          <template #default="{ row }"><span class="mono">{{ row.contract_no }}</span></template>
        </el-table-column>
        <el-table-column prop="title" label="标题" min-width="180" show-overflow-tooltip />
        <el-table-column prop="node_name" label="节点" width="130" />
        <el-table-column label="结果" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="resultTag[row.result] || 'info'">{{ resultLabel[row.result] || row.result }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="comment" label="意见" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">{{ row.comment || "-" }}</template>
        </el-table-column>
        <el-table-column prop="acted_at" label="时间" width="170" />
      </DataTable>
    </div>

    <el-dialog v-model="dialogOpen" :title="modeMeta[mode].title" width="520px">
      <div class="dialog-sub">
        {{ current?.title }} · {{ current?.node_name }}
      </div>
      <div v-if="mode === 'approve'" class="inline-note">审批通过后的流转 <HintTip content="通过后流程自动流转到下一节点；若这是最后一个节点，合同状态将更新为「已通过」，并向下方选定的收件人发送通知。" /></div>
      <div v-else-if="mode === 'reject'" class="inline-note">退回后回到草稿 <HintTip content="发起人可修改后重新提交。" /></div>
      <div v-else class="inline-note">转交后由新审批人处理</div>

      <el-form label-position="top">
        <el-form-item :label="mode === 'reject' ? '退回原因（必填）' : '审批意见'">
          <el-input v-model="form.comment" type="textarea" :rows="3" :placeholder="mode === 'reject' ? '请说明退回原因' : '填写审批意见，将记录在流程中'" />
        </el-form-item>
        <el-form-item v-if="mode === 'transfer'" label="转交给">
          <el-select v-model="form.to_username" filterable placeholder="选择接收人" style="width: 100%">
            <el-option
              v-for="user in data.users"
              :key="user.username"
              :label="`${user.display_name}（${user.username}）`"
              :value="user.username"
            />
          </el-select>
        </el-form-item>

        <template v-if="mode === 'approve'">
          <div class="notify-divider">审批完成通知</div>
          <el-form-item label="通知人员（站内）">
            <el-select
              v-model="form.notify_user_ids"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
              placeholder="选择完成后要通知的人员"
              style="width: 100%"
            >
              <el-option
                v-for="user in data.users"
                :key="user.id"
                :label="`${user.display_name}（${user.username}）`"
                :value="user.id"
              >
                <span>{{ user.display_name }}</span>
                <span class="option-hint">{{ user.email || user.department || user.username }}</span>
              </el-option>
            </el-select>
            <div class="tool-hint">仅在审批全部通过时发送；中途节点的选择会保留到最后。</div>
          </el-form-item>
          <el-form-item label="外部邮箱（选填，可输入非系统人员）">
            <el-select
              v-model="form.notify_emails"
              multiple
              filterable
              allow-create
              default-first-option
              collapse-tags
              collapse-tags-tooltip
              placeholder="输入邮箱后回车添加"
              style="width: 100%"
            />
            <div class="tool-hint">已填写邮箱的系统用户会同时收到邮件（需先在邮件设置中启用 SMTP）。</div>
          </el-form-item>
          <el-form-item label="通知附言（选填）">
            <el-input v-model="form.notify_message" type="textarea" :rows="2" placeholder="例如：请留意原件归档" />
          </el-form-item>
        </template>
      </el-form>

      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button :type="modeMeta[mode].type" :loading="busy" @click="submit">
          {{ modeMeta[mode].button }}
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="batchOpen" title="批量通过审批" width="620px">
      <div class="inline-note">批量通过说明 <HintTip content="将对你勾选的待办统一通过并写入同一审批意见；每条待办独立校验，已流转或已处理的会自动跳过。" /></div>
      <el-form label-position="top">
        <el-form-item label="审批意见（将应用到所有选中待办）">
          <el-input
            v-model="batchComment"
            type="textarea"
            :rows="3"
            placeholder="填写审批意见，将记录在流程中"
          />
        </el-form-item>
      </el-form>
      <div v-if="batchResult" class="batch-result">
        <div class="import-summary">
          <el-tag type="info">共 {{ batchResult.total }} 条</el-tag>
          <el-tag type="success">成功 {{ batchResult.approved }} 条</el-tag>
          <el-tag v-if="batchResult.failed" type="danger">失败 {{ batchResult.failed }} 条</el-tag>
        </div>
        <DataTable
          v-if="batchResult.failed"
          :data="batchResult.items.filter((item) => !item.ok)"
          :auto-height="false"
          :paginated="false"
          size="small"
          border
          max-height="220"
        >
          <el-table-column prop="title" label="合同" min-width="160" show-overflow-tooltip />
          <el-table-column prop="message" label="失败原因" min-width="200" show-overflow-tooltip />
        </DataTable>
      </div>
      <template #footer>
        <el-button @click="batchOpen = false">关闭</el-button>
        <el-button
          type="success"
          :loading="batchBusy"
          :disabled="!selectedIds.length"
          @click="submitBatch"
        >
          确认批量通过（{{ selectedIds.length }}）
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.dialog-sub { font-size: 12.5px; color: var(--app-muted); margin-bottom: 12px; }
.notify-divider {
  font-size: 12.5px; font-weight: 700; color: var(--app-brand, #4f46e5);
  border-top: 1px solid var(--app-line, #e8ebf2); padding-top: 12px; margin: 4px 0 12px;
}
.option-hint { float: right; color: var(--app-muted); font-size: 12px; }
.todo-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  padding: 8px 12px;
  background: #fff;
  border: 1px solid var(--app-line);
  border-radius: 10px;
}
.todo-main { display: flex; align-items: flex-start; gap: 8px; min-width: 0; flex: 1 1 260px; }
.todo-check { margin-top: 1px; height: auto; }
.todo-card.is-selected { border-color: #a7f3d0; box-shadow: 0 0 0 2px rgba(16, 185, 129, 0.12); }
.batch-result { margin-top: 4px; }
.import-summary { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
</style>
